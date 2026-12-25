from __future__ import annotations
import logging
from PySide6.QtCore import QPointF, QRectF, Qt
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_CREATED,
)
from screen_selector.selector.application.mode_feature_profiles import (
    feature_kind_for_interaction_mode,
)
from screen_selector.selector.domain.feature_geometry import (
    geometry_from_points,
    target_offset,
)
from ..geometry_qt_adapter import geometry_from_rect
from screen_selector.selector.domain.feature_sampling import (
    summarize_grid,
    summarize_region,
)
from screen_selector.selector.domain.features import FeatureKind, ImagePrimitiveFeature
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftSource,
    finalize_region_draft,
)
from screen_selector.selector.ui.canvas.interaction.magnetic_lasso import (
    MagneticLassoPathUnavailable,
    MagneticLassoSession,
    options_for_controller,
    report_magnetic_lasso_status,
    resolve_magnetic_lasso_input,
)
from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.selector.ui.canvas.interaction.creation_support import (
    current_region_draft_owner,
    region_draft_context_for_controller,
    reject_polygon_completion,
)
from screen_selector.shared.enums import InteractionMode

logger = logging.getLogger(__name__)


class FeatureCreationTool:
    def __init__(self, context, edits, policy, store, sampling):
        self.context = context
        self.edits = edits
        self.policy = policy
        self.store = store
        self.sampling = sampling
        self.is_creating_feature = False
        self.creation_kind = None
        self.is_creating_polygon = False
        self.is_creating_lasso = False
        self.magnetic_lasso_session = None
        self.region_draft = None
        self._lasso_interaction_active = False

    def reset_state(self) -> None:
        polygon_was_active = self.is_creating_polygon
        self.is_creating_feature = False
        self.creation_kind = None
        self.is_creating_polygon = False
        self.is_creating_lasso = False
        self.magnetic_lasso_session = None
        self.region_draft = None
        if polygon_was_active:
            self.context.events.interaction_gesture_finished.emit("region_draft")
        self._finish_lasso_interaction()

    def handle_mouse_press(self, event, mode: InteractionMode) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        feature_kind = feature_kind_for_interaction_mode(mode)
        if feature_kind and (
            not self.policy._feature_kind_allowed(
                feature_kind, f"handle_mouse_press.{mode.value}"
            )
        ):
            return True
        pos = self.context.view.map_widget_to_canvas(event.position())
        if mode == InteractionMode.PICK_PIXEL:
            self._create_pixel_feature(pos)
            return True
        if mode in {
            InteractionMode.CREATE_FEATURE_REGION,
            InteractionMode.CREATE_FEATURE_ELLIPSE,
            InteractionMode.CAPTURE_PATTERN,
            InteractionMode.CREATE_REGION_GRID,
        }:
            self._start_rect_creation(
                pos,
                self._kind_for_mode(mode),
                mode=mode,
                shape_type=(
                    "ellipse"
                    if mode == InteractionMode.CREATE_FEATURE_ELLIPSE
                    else "rect"
                ),
            )
            self.context.canvas_controller.update_view()
            return True
        if mode == InteractionMode.CREATE_FEATURE_POLYGON:
            self._handle_polygon_press(pos, mode=mode)
            return True
        if mode == InteractionMode.CREATE_FEATURE_LASSO:
            self._start_lasso_creation(pos, mode=mode)
            self.context.canvas_controller.update_view()
            return True
        if mode == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO:
            self._handle_magnetic_lasso_press(pos, mode=mode)
            self.context.canvas_controller.update_view()
            return True
        if mode == InteractionMode.SET_FEATURE_TARGET:
            self.edits._set_target_for_selected(pos)
            return True
        return False

    def handle_mouse_move(self, event, mode: InteractionMode) -> bool:
        pos = self.context.view.map_widget_to_canvas(event.position())
        if (
            self.is_creating_feature
            and mode
            in {
                InteractionMode.CREATE_FEATURE_REGION,
                InteractionMode.CREATE_FEATURE_ELLIPSE,
                InteractionMode.CAPTURE_PATTERN,
                InteractionMode.CREATE_REGION_GRID,
            }
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._update_rect_creation(pos)
            self.context.canvas_controller.update_view()
            return True
        if mode == InteractionMode.CREATE_FEATURE_POLYGON and self.is_creating_polygon:
            self._update_polygon_preview(pos)
            self.context.canvas_controller.update_view()
            return True
        if (
            mode == InteractionMode.CREATE_FEATURE_LASSO
            and self.is_creating_lasso
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._update_lasso_preview(pos)
            self.context.canvas_controller.update_view()
            return True
        if (
            mode == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO
            and self.is_creating_lasso
        ):
            session = self.magnetic_lasso_session
            if session is not None:
                if not self._magnetic_lasso_input_is_current(session):
                    return True
                session.update_preview(pos, close_radius=self._close_snap_radius())
                self._sync_magnetic_lasso_preview()
                self.context.canvas_controller.update_view()
            return True
        return False

    def handle_mouse_release(self, event, mode: InteractionMode) -> bool:
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if mode == InteractionMode.CREATE_FEATURE_LASSO and self.is_creating_lasso:
            self._update_lasso_preview(
                self.context.view.map_widget_to_canvas(event.position())
            )
            self._finish_lasso_creation()
            self.context.canvas_controller.update_view()
            return True
        if (
            mode == InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO
            and self.is_creating_lasso
        ):
            self.context.canvas_controller.update_view()
            return True
        if not self.is_creating_feature:
            return False
        if mode not in {
            InteractionMode.CREATE_FEATURE_REGION,
            InteractionMode.CREATE_FEATURE_ELLIPSE,
            InteractionMode.CAPTURE_PATTERN,
            InteractionMode.CREATE_REGION_GRID,
        }:
            return False
        pos = self.context.view.map_widget_to_canvas(event.position())
        self._update_rect_creation(pos)
        self._finish_rect_feature()
        self.reset_state()
        self.context.canvas_controller.update_view()
        return True

    def region_draft_payload(self):
        if self.is_creating_polygon or self.is_creating_lasso:
            draft = self.region_draft
            if draft is not None:
                return draft.preview_payload()
        if self.is_creating_feature:
            draft = self.region_draft
            if draft is not None:
                payload = draft.preview_payload()
                bounds = draft.bounds
                if bounds is not None and bounds.width >= 2 and (bounds.height >= 2):
                    return payload
            return None

    def _create_pixel_feature(self, pos: QPointF) -> None:
        if not self.policy._ensure_source_image_for_operation("pick_pixel"):
            return
        sample = self.sampling.sample_pixel(pos)
        if sample is None:
            return
        point, color = sample
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.PIXEL,
            name="Pixel",
            point=point,
            color=color,
        )
        self.store._add_feature(feature, action=ACTION_FEATURE_CREATED)

    def _start_rect_creation(
        self,
        pos: QPointF,
        kind: FeatureKind,
        *,
        mode: InteractionMode,
        shape_type: str = "rect",
    ) -> None:
        if not self.policy._feature_kind_allowed(kind, "start_rect_creation"):
            return
        self.is_creating_feature = True
        self.creation_kind = kind
        self.region_draft = RegionDraft.rect(
            region_draft_context_for_controller(self.context, mode=mode),
            pos,
            current_point=pos,
        )

    def _update_rect_creation(self, pos: QPointF) -> None:
        self.region_draft = self.region_draft.update_rect(pos)

    def _clear_rect_creation(self) -> None:
        self.is_creating_feature = False
        self.creation_kind = None
        if self.region_draft and self.region_draft.shape in {"rect", "ellipse"}:
            self.region_draft = None

    def _clear_polygon_creation(self) -> None:
        polygon_was_active = self.is_creating_polygon
        self.is_creating_polygon = False
        if self.region_draft and self.region_draft.shape == "polygon":
            self.region_draft = None
        if polygon_was_active:
            self.context.events.interaction_gesture_finished.emit("region_draft")

    def _clear_lasso_creation(self) -> None:
        self.is_creating_lasso = False
        self.magnetic_lasso_session = None
        if self.region_draft and self.region_draft.shape == "path":
            self.region_draft = None
        self._finish_lasso_interaction()

    def _start_lasso_creation(self, pos: QPointF, *, mode: InteractionMode) -> None:
        if not self.policy._feature_kind_allowed(
            FeatureKind.REGION, "start_lasso_creation"
        ):
            return
        self.is_creating_lasso = True
        self._start_lasso_interaction(magnetic=False)
        self.region_draft = RegionDraft.path(
            region_draft_context_for_controller(self.context, mode=mode),
            first_point=pos,
        )

    def _close_snap_radius(self) -> float:
        return geometry_settings_for_controller(
            self.context.canvas_controller
        ).get_close_snap_radius()

    def _handle_magnetic_lasso_press(
        self, pos: QPointF, *, mode: InteractionMode
    ) -> None:
        if not self.policy._feature_kind_allowed(
            FeatureKind.REGION, "start_magnetic_lasso_creation"
        ):
            return
        if not self.is_creating_lasso:
            resolved_input = resolve_magnetic_lasso_input(self.context)
            if resolved_input is None:
                return
            self.is_creating_lasso = True
            self._start_lasso_interaction(magnetic=True)
            options = options_for_controller(self.context)
            try:
                self.magnetic_lasso_session = MagneticLassoSession.begin(
                    resolved_input.image, pos, options, input_token=resolved_input.token
                )
            except MagneticLassoPathUnavailable as exc:
                logger.warning(
                    "Magnetic lasso unavailable: %s", exc.unavailable.code.value
                )
                report_magnetic_lasso_status(self, exc.unavailable)
                self.is_creating_lasso = False
                self._finish_lasso_interaction()
                return
            self.region_draft = RegionDraft.path(
                region_draft_context_for_controller(
                    self.context,
                    mode=mode,
                    tool_options={
                        "width": options.width,
                        "contrast": options.contrast,
                        "frequency": options.frequency,
                    },
                    pixel_input_token=resolved_input.token,
                ),
                first_point=pos,
                source=RegionDraftSource.MAGNETIC_LASSO,
            )
            self._sync_magnetic_lasso_preview()
            return
        session = self.magnetic_lasso_session
        if session is None:
            return
        if not self._magnetic_lasso_input_is_current(session):
            return
        session.commit_at(pos, close_radius=self._close_snap_radius())
        self._sync_magnetic_lasso_preview()
        if session.close_requested:
            self.finish_magnetic_lasso_creation()

    def _sync_magnetic_lasso_preview(self) -> None:
        session = self.magnetic_lasso_session
        if session is None:
            return
        draft = self.region_draft
        if draft is None:
            return
        self.region_draft = draft.with_magnetic_preview(
            points=session.points(),
            anchor_points=session.anchor_points,
            cursor_point=session.cursor_point,
            detection_radius=session.detection_radius,
            close_requested=session.close_requested,
            tool_options={
                "width": session.options.width,
                "contrast": session.options.contrast,
                "frequency": session.options.frequency,
            },
        )
        report_magnetic_lasso_status(self, session.last_unavailable)

    def finish_magnetic_lasso_creation(self, *, confirmed: bool = False) -> bool:
        session = self.magnetic_lasso_session
        if session is None or not self.is_creating_lasso:
            return False
        if not self._magnetic_lasso_input_is_current(session):
            return False
        if session.last_unavailable is not None:
            report_magnetic_lasso_status(self, session.last_unavailable)
            return False
        session.commit_preview()
        self._sync_magnetic_lasso_preview()
        if not confirmed:
            self.context.canvas_controller.update_view()
            return True
        created = self._finish_lasso_creation()
        self.context.canvas_controller.update_view()
        return created

    def cancel_magnetic_lasso_creation(self) -> bool:
        session = self.magnetic_lasso_session
        if session is None:
            return False
        if session.cancellation is not None:
            session.cancellation.cancel()
        self._clear_lasso_creation()
        self.context.canvas_controller.update_view()
        return True

    def undo_magnetic_lasso_anchor(self) -> bool:
        session = self.magnetic_lasso_session
        if session is None:
            return False
        if not self._magnetic_lasso_input_is_current(session):
            return False
        changed = session.undo_anchor(close_radius=self._close_snap_radius())
        if changed:
            self._sync_magnetic_lasso_preview()
            self.context.canvas_controller.update_view()
        return changed

    def widen_magnetic_lasso(self) -> bool:
        return self._adjust_magnetic_lasso_width(1)

    def narrow_magnetic_lasso(self) -> bool:
        return self._adjust_magnetic_lasso_width(-1)

    def _adjust_magnetic_lasso_width(self, delta: int) -> bool:
        session = self.magnetic_lasso_session
        if session is None:
            return False
        if not self._magnetic_lasso_input_is_current(session):
            return False
        session.adjust_width(delta, close_radius=self._close_snap_radius())
        self._sync_magnetic_lasso_preview()
        self.context.canvas_controller.update_view()
        return True

    def _start_lasso_interaction(self, *, magnetic: bool) -> None:
        if self._lasso_interaction_active:
            return
        self._lasso_interaction_active = True
        self.context.events.interaction_gesture_started.emit(
            "magnetic_lasso" if magnetic else "region_draft"
        )

    def _finish_lasso_interaction(self) -> None:
        if not self._lasso_interaction_active:
            return
        self._lasso_interaction_active = False
        self.context.events.interaction_gesture_finished.emit("magnetic_lasso")
        self.context.events.interaction_gesture_finished.emit("region_draft")

    def _magnetic_lasso_input_is_current(self, session) -> bool:
        if (
            resolve_magnetic_lasso_input(
                self.context, expected_token=getattr(session, "input_token", None)
            )
            is not None
        ):
            return True
        self.cancel_magnetic_lasso_creation()
        return False

    def refresh_magnetic_lasso_preview(self) -> bool:
        session = self.magnetic_lasso_session
        if session is None:
            return False
        if not self._magnetic_lasso_input_is_current(session):
            return False
        session.update_preview(
            session.cursor_point,
            close_radius=self._close_snap_radius(),
            allow_auto_anchor=False,
        )
        self._sync_magnetic_lasso_preview()
        self.context.canvas_controller.update_view()
        return True

    def finish_polygon_creation(self, force_close: bool = False) -> bool:
        if not self.policy._feature_kind_allowed(
            FeatureKind.REGION, "finish_polygon_creation"
        ):
            self._clear_polygon_creation()
            return False
        draft = self.region_draft
        if not self.is_creating_polygon or draft is None:
            return False
        del force_close
        draft = draft.close_explicitly()
        result = finalize_region_draft(
            draft,
            current_owner=current_region_draft_owner(self.context),
            min_extent=2.0,
            min_area=4.0,
        )
        candidate = result.geometry
        if not result.accepted or candidate is None:
            logger.debug(
                "FeatureController: polygon draft rejected: %s",
                [issue.code.value for issue in result.issues],
            )
            reject_polygon_completion(self, result)
            return False
        geometry = geometry_from_points(list(candidate.points), "polygon")
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.REGION,
            name="Polygon",
            geometry=geometry,
            summary=summarize_region(self.context._canonical_pixmap(), geometry),
        )
        created = self.store._add_feature(feature, action=ACTION_FEATURE_CREATED)
        self._clear_polygon_creation()
        return created

    def _finish_rect_feature(self) -> None:
        draft = self.region_draft
        if (
            draft is None
            or draft.shape not in {"rect", "ellipse"}
            or self.creation_kind is None
        ):
            self._clear_rect_creation()
            return
        result = finalize_region_draft(
            draft,
            current_owner=current_region_draft_owner(self.context),
            min_extent=2.0,
            min_area=4.0,
        )
        candidate = result.geometry
        if not result.accepted or candidate is None:
            self._clear_rect_creation()
            return
        bounds = candidate.bounds
        rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
        geometry = geometry_from_rect(rect, candidate.kind.value)
        kind = self.creation_kind
        if kind in {FeatureKind.PATTERN, FeatureKind.REGION_GRID} and (
            not self.policy._ensure_source_image_for_operation(kind.value)
        ):
            self._clear_rect_creation()
            return
        feature = ImagePrimitiveFeature(
            kind=kind,
            name={
                FeatureKind.REGION: "Region",
                FeatureKind.PATTERN: "Pattern",
                FeatureKind.REGION_GRID: "Grid",
            }.get(kind, "Feature"),
            geometry=geometry,
            summary=summarize_region(self.context._canonical_pixmap(), geometry),
        )
        if kind == FeatureKind.PATTERN:
            target = geometry.center
            feature.target_point = target
            feature.target_offset = target_offset(geometry, target)
            feature.pattern = {
                "similarity": 0.8,
                "exact": False,
                "resize_factor": 1.0,
                "has_mask": False,
            }
        elif kind == FeatureKind.REGION_GRID:
            feature.grid = summarize_grid(
                self.context._canonical_pixmap(), geometry, rows=3, cols=3
            )
        self.store._add_feature(feature, action=ACTION_FEATURE_CREATED)
        self._clear_rect_creation()

    def _finish_lasso_creation(self) -> bool:
        draft = self.region_draft
        if draft is None or len(draft.points) < 2:
            self._clear_lasso_creation()
            return False
        if draft.close_requested:
            draft = draft.close_explicitly()
            self.region_draft = draft
        session = self.magnetic_lasso_session
        result = finalize_region_draft(
            draft,
            current_owner=current_region_draft_owner(
                self.context, pixel_input_token=getattr(session, "input_token", None)
            ),
            min_extent=2.0,
            min_area=4.0,
        )
        candidate = result.geometry
        if not result.accepted or candidate is None:
            logger.debug(
                "FeatureController: lasso draft rejected: %s",
                [issue.code.value for issue in result.issues],
            )
            self._clear_lasso_creation()
            return False
        geometry = geometry_from_points(
            list(candidate.points),
            "polygon" if candidate.kind.value == "polygon" else "path",
        )
        try:
            summary = summarize_region(self.context._canonical_pixmap(), geometry)
        except ValueError as exc:
            logger.warning("FeatureController: invalid lasso draft rejected: %s", exc)
            self._clear_lasso_creation()
            return False
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.REGION,
            name=(
                "Magnetic Lasso"
                if draft.source is RegionDraftSource.MAGNETIC_LASSO
                else "Lasso"
            ),
            geometry=geometry,
            summary=summary,
        )
        created = self.store._add_feature(feature, action=ACTION_FEATURE_CREATED)
        self._clear_lasso_creation()
        return created

    @staticmethod
    def _kind_for_mode(mode: InteractionMode) -> FeatureKind:
        if mode == InteractionMode.CAPTURE_PATTERN:
            return FeatureKind.PATTERN
        if mode == InteractionMode.CREATE_REGION_GRID:
            return FeatureKind.REGION_GRID
        return FeatureKind.REGION

    def _handle_polygon_press(self, pos: QPointF, *, mode: InteractionMode) -> None:
        if not self.is_creating_polygon:
            self.is_creating_polygon = True
            self.context.events.interaction_gesture_started.emit("region_draft")
            self.region_draft = RegionDraft.polygon(
                region_draft_context_for_controller(self.context, mode=mode)
            )
        self._update_polygon_preview(pos)
        if self.region_draft.is_close_requested(min_points=3):
            self.finish_polygon_creation(force_close=True)
            return
        self.region_draft = self.region_draft.add_point(pos)
        self.context.canvas_controller.update_view()

    def _update_polygon_preview(self, pos: QPointF) -> None:
        self.region_draft = self.region_draft.update_polygon_preview(
            pos,
            geometry_settings_for_controller(
                self.context.canvas_controller
            ).get_close_snap_radius(),
        )

    def _update_lasso_preview(self, pos: QPointF) -> None:
        self.region_draft = self.region_draft.append_path_point(
            pos,
            geometry_settings_for_controller(
                self.context.canvas_controller
            ).get_close_snap_radius(),
        )

    @staticmethod
    def _is_closed_path(points: list[tuple[float, float]], eps: float = 1.0) -> bool:
        if len(points) < 3:
            return False
        x0, y0 = (float(points[0][0]), float(points[0][1]))
        xN, yN = (float(points[-1][0]), float(points[-1][1]))
        return abs(x0 - xN) <= eps and abs(y0 - yN) <= eps

    @property
    def canvas_controller(self):
        return self.context.canvas_controller

    @property
    def main_window_logic(self):
        return self.context.main_window_logic

    @property
    def view(self):
        return self.context.view
