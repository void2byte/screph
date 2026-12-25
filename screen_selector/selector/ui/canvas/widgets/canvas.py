"""Canvas widget: viewport and Qt facade over input and rendering owners."""
from contextlib import contextmanager
from dataclasses import replace
from PySide6.QtWidgets import QToolTip, QWidget
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap, QCursor
from PySide6.QtCore import QEvent, Qt, Signal, QPoint, QPointF, QRectF, QSize, QTimer
from screen_selector.cursor_guides import (
    CURSOR_GUIDES_CURSOR_MODE_COUPLED,
    CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
    DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
)
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.ui.canvas.coordinates import ImageCoordinateMapper
from screen_selector.selector.domain.canvas_layers import (
    CanvasLayerStack,
    CanvasLayerState,
    default_canvas_layers,
)
from screen_selector.selector.domain.measurement import LineMeasurement
from screen_selector.selector.domain.canvas_render_snapshot import (
    BorrowedCanvasRenderView,
)
from screen_selector.selector.domain.canvas_projection_state import (
    CanvasViewProjectionState,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasOverlayEnvelope,
    CanvasPresentationDisplayMode,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM, covering_pixels

# ElementRendererView and EdgeRendererView are expected to be in the same directory
from screen_selector.selector.ui.canvas.widgets.interaction_overlay import (
    CanvasInteractionOverlay,
)
from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import (
    EdgeRendererView,
)
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import (
    ElementRendererView,
)
from screen_selector.selector.ui.canvas.rendering.feature_renderer_view import (
    FeatureRendererView,
)
from screen_selector.selector.ui.canvas.rendering.frame_fill import frame_reveal_path
from screen_selector.selector.ui.canvas.rendering import (
    BaseImageRenderer,
    CursorGuidesRenderer,
    PixelGridRenderer,
    ProfileLineRenderer,
    resolve_interpolation,
)
from screen_selector.selector.ui.canvas.interaction.input_state import (
    CanvasInputStateSnapshot,
)
from screen_selector.selector.ui.canvas.interaction.input_adapter import (
    CanvasInputAdapter,
)
from screen_selector.selector.ui.canvas.rendering.raster_surface import (
    CanvasRasterSurface,
    CanvasRasterSurfaceSnapshot,
)
from screen_selector.selector.ui.canvas.rendering.presentation_surface import (
    CanvasPresentationSurface,
    CanvasPresentationSurfaceSnapshot,
)
from screen_selector.selector.ui.canvas.rendering.selection_locator import (
    CanvasSelectionLocator,
)
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import (
    CanvasViewAidDefinition,
    CanvasViewAidDrawContext,
    CanvasViewAidRegistry,
)


class CanvasWidgetView(QWidget):
    mouse_press_signal = Signal(object)
    frame_key_signal = Signal(object)
    mouse_move_signal = Signal(object)
    inspection_pointer_signal = Signal(object)
    mouse_release_signal = Signal(object)
    mouse_wheel_signal = Signal(object)
    mouse_leave_signal = Signal()
    view_state_changed = Signal(object)
    pan_delta_signal = Signal(object)
    profile_line_started = Signal(object)
    profile_line_changed = Signal(object)
    profile_line_finished = Signal(object)
    canvas_double_click_signal = Signal(object)
    element_double_clicked_signal = Signal(str)  # Pass the element ID
    temporal_overlay_clicked = Signal(str, object)
    component_evidence_overlay_clicked = Signal(str, object)
    viewport_pointer_moved = Signal(object)
    interaction_started = Signal()
    interaction_focus_lost = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        from screen_selector.selector.ui.canvas.widgets.frame_hint import (
            FrameActionHint,
        )

        self.frame_action_hint = FrameActionHint(self)
        from .relation_handle import CanvasRelationHandle

        self.frame_relation_handle = CanvasRelationHandle(self)
        from .cursor_hint import CanvasCursorHint

        self.cursor_hints_enabled = True
        self.cursor_action_hint = CanvasCursorHint(self)
        from screen_selector.selector.ui.canvas.rendering.paint_pipeline import (
            CanvasPaintPipeline,
        )

        self._paint_pipeline = CanvasPaintPipeline()
        from screen_selector.selector.ui.canvas.widgets.tooltip_presenter import (
            CanvasTooltipPresenter,
        )

        self._tooltip_presenter = CanvasTooltipPresenter()
        self._raster_surface = CanvasRasterSurface()
        self.element_renderer = ElementRendererView()
        self.edge_renderer = EdgeRendererView()
        self.feature_renderer = FeatureRendererView()
        self.base_image_renderer = BaseImageRenderer()
        self.pixel_grid_renderer = PixelGridRenderer()
        self.profile_line_renderer = ProfileLineRenderer()
        self.cursor_guides_renderer = CursorGuidesRenderer()
        self._selection_style = SelectionStyleSettings()
        # apply the default style
        self.element_renderer.set_style(self._selection_style)
        self.edge_renderer.set_style(self._selection_style)

        # Data that the controller will pass in for drawing
        self.elements_to_draw = {}
        self.selected_element_id = None
        self.multi_selected_element_ids = set()
        self.cv_context_annotations: dict[str, str] = {}
        self.authoring_annotations = {}
        self.source_node_highlight_id = None  # ID of the element from which the edge is being dragged
        # View aid: markup placed on the current timeline frame. It never
        # changes selection and is owned by the Selector frame highlighter.
        self.frame_markup_highlight_ids: frozenset[str] = frozenset()
        self.edges_to_draw = []
        self.edge_paths_to_draw = None
        self.features_to_draw = {}
        self.feature_statuses_to_draw = {}
        self.feature_semantics_to_draw = {}
        self.selected_feature_id = None
        self.multi_selected_feature_ids = set()
        self.hover_feature_id = None
        self.feature_matches_to_draw = {}
        self.selected_feature_match_id = None

        self.temp_edge_points = None  # (start_pos, current_pos)
        self.control_points_to_draw = (
            []
        )  # List of (center_qpointf, element_id, marker_type)
        self.resize_handles_to_draw = None  # dict[ResizeHandleType, QRectF]
        self.resize_handles_layer = "annotations"
        self.resize_handles_scale = CANVAS_ZOOM.default

        self.setMouseTracking(True)
        self.setMinimumSize(800, 600)  # Same as in the old canvas
        # Zoom/Pan state
        self.scale_factor = CANVAS_ZOOM.default
        self._view_state_notification_depth = 0
        self._view_state_notification_pending = False
        self.interpolation_policy = "auto"
        self.resolved_interpolation = "nearest"
        # Grid is an automatic high-zoom aid.  The toggle disables/enables the
        # aid; visibility starts at PixelGridRenderer.GRID_THRESHOLD.
        self.pixel_grid_enabled = True
        self.pixel_grid_values_enabled = True
        self.cursor_guides_payload: dict[str, object] = {}
        self._cursor_guides_global_point: QPointF | None = None
        self._frame_fill_reveal_path = QPainterPath()
        self._tool_cursor_shape = Qt.CursorShape.ArrowCursor
        self._input_cursor_override: Qt.CursorShape | None = None
        self._synthetic_cursor_active = False
        self._interaction_overlay = CanvasInteractionOverlay(self)
        # While the zoom changes (a wheel notch, a spin, an animated zoom),
        # markup is shown from the last sharp layers rescaled; a quiet moment
        # after the last change paints it sharp again.
        self.zoom_preview_active = False
        self._zoom_settle_timer = QTimer(self)
        self._zoom_settle_timer.setSingleShot(True)
        self._zoom_settle_timer.setInterval(self.ZOOM_PREVIEW_GAP_MS)
        self._zoom_settle_timer.timeout.connect(self._finish_zoom_preview)
        self.canvas_layer_states = default_canvas_layers()
        self._input_adapter = CanvasInputAdapter(self)
        self._measurements: tuple[LineMeasurement, ...] = ()
        self._selected_measurement_id = ""
        self._view_aids = CanvasViewAidRegistry()
        self._selection_locator = CanvasSelectionLocator(self)
        self._selection_locator.changed.connect(self._repaint_selection_locator)
        self.pane_id = "primary"
        self.projection_read_only = False
        self._projection_hub = None
        self._projection_applying = False
        self._projection_source_revision = -1
        self._projection_context_revision = -1
        self._projection_render_revision = -1
        self._presentation_surface = CanvasPresentationSurface(
            self._raster_surface,
            display_changed=self._on_presentation_display_changed,
        )
        self._linked_cursor_canvas_point: QPointF | None = None
        # The part of the image this pane shows; None is the whole image.
        self._image_crop_rect: QRectF | None = None
        from .pasteboard import CanvasPasteboard

        # The margin around the image lives in the hosting scroll area.
        self._pasteboard = CanvasPasteboard(self)

    def set_cursor_hints_enabled(self, enabled: bool) -> None:
        """Apply the display preference without changing the active gesture."""
        self.cursor_hints_enabled = bool(enabled)
        if self.cursor_hints_enabled:
            self.cursor_action_hint.refresh_current()
        else:
            self.cursor_action_hint.hide()

    @property
    def base_pixmap(self) -> QPixmap | None:
        """Compatibility view of the canonical raster; prefer canonical_pixmap()."""

        return self._raster_surface.base_pixmap

    @property
    def base_image(self) -> QImage | None:
        return self._raster_surface.base_image

    @property
    def display_pixmap(self) -> QPixmap | None:
        return self._raster_surface.display_pixmap

    @property
    def display_image(self) -> QImage | None:
        return self._raster_surface.display_image

    @property
    def display_transform_active(self) -> bool:
        return self._raster_surface.display_transform_active

    @property
    def image_context(self) -> CanvasImageContext:
        return self._raster_surface.image_context

    @image_context.setter
    def image_context(self, context: CanvasImageContext | dict | None) -> None:
        self._raster_surface.set_image_context(context)

    def raster_surface_state(self) -> CanvasRasterSurfaceSnapshot:
        return self._raster_surface.snapshot()

    def canonical_pixmap(self) -> QPixmap | None:
        return self._raster_surface.base_pixmap

    def canonical_image(self) -> QImage | None:
        return self._raster_surface.base_image

    def presentation_surface_state(self) -> CanvasPresentationSurfaceSnapshot:
        return self._presentation_surface.snapshot()

    def current_presentation_frame(self) -> object | None:
        return self._presentation_surface.frame

    @property
    def presentation_frame(self) -> object | None:
        return self._presentation_surface.frame

    @presentation_frame.setter
    def presentation_frame(self, frame: object | None) -> None:
        self._presentation_surface.replace_frame_for_compatibility(frame)

    @property
    def presentation_id(self) -> str:
        return self._presentation_surface.presentation_id

    @property
    def presentation_material_payload(self) -> object | None:
        return self._presentation_surface.material_payload

    @property
    def presentation_display_payload(self) -> QImage | None:
        return self._presentation_surface.display_payload

    @property
    def presentation_display_mode(self) -> CanvasPresentationDisplayMode:
        return self._presentation_surface.display_mode

    @property
    def cv_overlay_image(self) -> QImage | None:
        return self._view_aids.payload("cv")[0]

    @property
    def cv_overlay_alpha(self) -> int:
        return int(self._view_aids.payload("cv")[1])

    @cv_overlay_alpha.setter
    def cv_overlay_alpha(self, value: int) -> None:
        self._view_aids.set_cv_style(alpha=value)

    @property
    def cv_overlay_stroke_width(self) -> int:
        return int(self._view_aids.payload("cv")[2])

    @cv_overlay_stroke_width.setter
    def cv_overlay_stroke_width(self, value: int) -> None:
        self._view_aids.set_cv_style(stroke_width=value)

    @property
    def cv_overlay_fill(self) -> bool:
        return bool(self._view_aids.payload("cv")[3])

    @cv_overlay_fill.setter
    def cv_overlay_fill(self, value: bool) -> None:
        self._view_aids.set_cv_style(fill=value)

    @property
    def action_cv_candidate_overlay(self) -> dict:
        return self._view_aids.payload("action_cv")

    @property
    def temporal_cv_overlay(self) -> dict:
        return self._view_aids.payload("temporal_cv")

    @property
    def component_evidence_overlay(self) -> dict:
        return self._view_aids.payload("component_evidence")

    @property
    def agent_preview_overlay(self) -> dict:
        return self._view_aids.payload("agent_preview")

    @property
    def active_segment_line(self) -> tuple[QPointF, QPointF] | None:
        return self._view_aids.payload("active_segment_line")

    @property
    def object_marquee_overlay(self) -> dict:
        return self._view_aids.payload("object_marquee")

    @property
    def region_draft_overlay(self) -> dict:
        return self._view_aids.payload("region_draft")

    def view_aid_payload(self, name: str) -> object:
        return self._view_aids.payload(name)

    def view_aid_region_at(self, name: str, point: QPointF) -> dict | None:
        return self._view_aids.hit_test(name, point)

    def set_projection_identity(self, pane_id: str, *, read_only: bool) -> None:
        normalized = str(pane_id or "").strip()
        if not normalized:
            raise ValueError("pane_id must be non-empty")
        self.pane_id = normalized
        self.projection_read_only = bool(read_only)

    def set_projection_hub(self, hub: object | None) -> None:
        self._projection_hub = hub

    def projection_state(self) -> CanvasViewProjectionState:
        """Return the public immutable identity currently accepted by this view."""

        return CanvasViewProjectionState(
            pane_id=str(self.pane_id),
            read_only=bool(self.projection_read_only),
            source_revision=int(self._projection_source_revision),
            context_revision=int(self._projection_context_revision),
            render_revision=int(self._projection_render_revision),
        )

    def apply_source_projection(
        self,
        source: object,
        context: object,
        *,
        source_revision: int,
        context_revision: int,
    ) -> bool:
        source_revision = int(source_revision)
        context_revision = int(context_revision)
        if source_revision < self._projection_source_revision:
            return False
        if (
            source_revision == self._projection_source_revision
            and context_revision < self._projection_context_revision
        ):
            return False
        previous_source_revision = self._projection_source_revision
        self._projection_applying = True
        try:
            self.set_image_source(source)
            self.set_image_context(context)
        finally:
            self._projection_applying = False
        self._projection_source_revision = source_revision
        self._projection_context_revision = context_revision
        if source_revision > previous_source_revision:
            self._projection_render_revision = -1
            self._presentation_surface.reset()
        return True

    def apply_render_snapshot(self, snapshot: BorrowedCanvasRenderView) -> bool:
        if not isinstance(snapshot, BorrowedCanvasRenderView):
            raise TypeError("snapshot must be BorrowedCanvasRenderView")
        if snapshot.source_revision != self._projection_source_revision:
            return False
        if snapshot.context_revision < self._projection_context_revision:
            return False
        if snapshot.render_revision <= self._projection_render_revision:
            return False
        self._projection_applying = True
        try:
            self.update_render_data(**snapshot.render_kwargs())
            self._measurements = snapshot.measurements
            self._selected_measurement_id = snapshot.selected_measurement_id
            self.set_profile_line(snapshot.profile_line)
            if snapshot.layer_stack is not None:
                self.set_canvas_layer_stack(snapshot.layer_stack)
            options = snapshot.view_options
            self.interpolation_policy = str(
                options.get("interpolation_policy", self.interpolation_policy)
            )
            self.pixel_grid_enabled = bool(
                options.get("pixel_grid_enabled", self.pixel_grid_enabled)
            )
            self.pixel_grid_values_enabled = bool(
                options.get(
                    "pixel_grid_values_enabled",
                    self.pixel_grid_values_enabled,
                )
            )
            self._set_cursor_guides_payload(options.get("cursor_guides"))
            self.resolved_interpolation = resolve_interpolation(
                self.interpolation_policy,
                self.scale_factor,
            )
        finally:
            self._projection_applying = False
        self._projection_context_revision = snapshot.context_revision
        self._projection_render_revision = snapshot.render_revision
        self.update()
        return True

    def apply_shared_display_image(
        self,
        image: QImage | None,
        *,
        active: bool,
        source_revision: int,
    ) -> bool:
        if int(source_revision) != self._projection_source_revision:
            return False
        self._projection_applying = True
        try:
            self.set_display_image(image, active=active)
        finally:
            self._projection_applying = False
        return True

    def apply_presentation_frame(self, frame: object) -> bool:
        """Mount one pane-local presentation without changing canonical pixels."""

        return self._presentation_surface.mount(
            frame,
            source_revision=self._projection_source_revision,
            context_revision=self._projection_context_revision,
            pane_id=self.pane_id,
        )

    def set_presentation_display_mode(
        self, mode: str | CanvasPresentationDisplayMode
    ) -> None:
        """Change only this pane's visualization of its current presentation."""

        self._presentation_surface.set_display_mode(mode, pane_id=self.pane_id)

    def _refresh_presentation_display(self) -> None:
        self._presentation_surface.refresh(pane_id=self.pane_id)

    def _on_presentation_display_changed(self) -> None:
        self._sync_content_size()
        self.update()
        self.publish_view_state()

    def apply_shared_overlay(self, name: str, payload: object) -> None:
        applying = self._projection_applying
        self._projection_applying = True
        try:
            self._view_aids.apply(name, payload)
        finally:
            self._projection_applying = applying
        self.update()

    def apply_overlay_envelope(self, envelope: CanvasOverlayEnvelope) -> None:
        if not isinstance(envelope, CanvasOverlayEnvelope):
            raise TypeError("CanvasOverlayEnvelope is required")
        self.apply_shared_overlay(
            envelope.descriptor.name,
            envelope.payload,
        )

    def register_shared_overlay_handler(self, overlay_id, handler) -> None:
        self._view_aids.register_handler(overlay_id, handler)

    def register_view_aid(
        self,
        definition: CanvasViewAidDefinition,
        *,
        initial_payload: object,
    ) -> None:
        self._view_aids.register(
            definition,
            initial_payload=initial_payload,
        )

    def set_linked_cursor_canvas_point(
        self,
        point: QPointF | tuple[float, float] | None,
    ) -> None:
        if point is None:
            self._linked_cursor_canvas_point = None
        elif isinstance(point, QPointF):
            self._linked_cursor_canvas_point = QPointF(point)
        else:
            self._linked_cursor_canvas_point = QPointF(
                float(point[0]),
                float(point[1]),
            )
        self.update()

    def linked_cursor_canvas_point(self) -> QPointF | None:
        point = self._linked_cursor_canvas_point
        return QPointF(point) if point is not None else None

    def apply_shared_view_option(self, name: str, value: object) -> None:
        applying = self._projection_applying
        self._projection_applying = True
        try:
            if name == "interpolation_policy":
                self.interpolation_policy = str(value or "auto")
                self.resolved_interpolation = resolve_interpolation(
                    self.interpolation_policy,
                    self.scale_factor,
                )
            elif name == "pixel_grid_enabled":
                self.pixel_grid_enabled = bool(value)
            elif name == "pixel_grid_values_enabled":
                self.pixel_grid_values_enabled = bool(value)
            elif name == "cursor_guides":
                self._set_cursor_guides_payload(value)
            elif name == "image_crop_rect":
                self.set_image_crop_rect(value)
            else:
                raise ValueError(f"Unsupported shared view option: {name}")
        finally:
            self._projection_applying = applying
        self.update()

    def _publish_shared_overlay(self, name: str, payload: object) -> None:
        if self._projection_applying or self._projection_hub is None:
            return
        publisher = getattr(self._projection_hub, "publish_overlay", None)
        if callable(publisher):
            publisher(name, payload)

    def _publish_view_option(self, name: str, value: object) -> None:
        if self._projection_applying or self._projection_hub is None:
            return
        publisher = getattr(self._projection_hub, "publish_view_option", None)
        if callable(publisher):
            publisher(name, value)

    @property
    def pasteboard(self):
        """The margin around the image and the zoom at the pointer near edges."""
        return self._pasteboard

    def image_crop_rect(self) -> QRectF | None:
        """The shown part of the image in canvas pixels, or None for all of it."""
        rect = self._image_crop_rect
        return QRectF(rect) if rect is not None else None

    def set_image_crop_rect(self, value) -> None:
        """Show only ``(x, y, width, height)`` of the image; ``None`` shows all.

        A view aid only: the widget keeps its size, and widget, canvas and
        image coordinates stay what they were. The image layers are painted
        inside the rectangle, and the margin of the pane is kept around it
        instead of around the whole image.
        """
        rect = None
        if value is not None:
            rect = value if isinstance(value, QRectF) else QRectF(*(float(item) for item in value))
            if rect.width() <= 0 or rect.height() <= 0:
                rect = None
        if rect == self._image_crop_rect:
            return
        self._image_crop_rect = QRectF(rect) if rect is not None else None
        self._pasteboard.set_shown_rect(self._image_crop_rect)
        self.update()

    def set_base_pixmap(self, pixmap: QPixmap | None):
        """Sets the base QPixmap (background)."""
        previous_size = self._source_size()
        self._raster_surface.set_base_pixmap(pixmap)
        self._source_changed(previous_size)

    def set_image_source(self, source) -> None:
        """Use the canonical source for both rendering and pixel overlays."""
        previous_size = self._source_size()
        self._raster_surface.set_image_source(source)
        self._source_changed(previous_size)

    def _source_size(self) -> tuple[int, int] | None:
        surface = self._raster_surface
        return (surface.width, surface.height) if surface.has_source else None

    def _source_changed(self, previous_size: tuple[int, int] | None) -> None:
        if self._raster_surface.has_source:
            self.setMinimumSize(1, 1)
        else:
            self.setMinimumSize(800, 600)
        self._sync_content_size()
        # A frame of the same size keeps the view; another image is centred.
        size = self._source_size()
        if size is not None and size != previous_size:
            self._pasteboard.centre_new_image()
        self.update()

    def set_image_context(self, context: CanvasImageContext | dict | None) -> None:
        self._raster_surface.set_image_context(context)

    def coordinate_mapper(self) -> ImageCoordinateMapper:
        return self._raster_surface.coordinate_mapper(
            scale_factor=self.scale_factor,
        )

    def update_render_data(
        self,
        elements=None,
        selected_id=None,
        multi_selected_element_ids=None,
        cv_context_annotations=None,
        authoring_annotations=None,
        source_node_id=None,
        edges=None,
        edge_paths=None,
        temp_edge=None,
        control_points=None,
        features=None,
        feature_statuses=None,
        feature_semantics=None,
        selected_feature_id=None,
        multi_selected_feature_ids=None,
        hover_feature_id=None,
        feature_matches=None,
        selected_feature_match_id=None,
        resize_handles_data=None,
        resize_handles_layer="annotations",
        resize_handles_scale=CANVAS_ZOOM.default,
    ):
        """Updates the data needed for drawing and requests a repaint."""
        if elements is not None:
            self.elements_to_draw = elements
        self.selected_element_id = selected_id
        self.multi_selected_element_ids = set(multi_selected_element_ids or [])
        self.cv_context_annotations = dict(cv_context_annotations or {})
        self.authoring_annotations = dict(authoring_annotations or {})
        self.source_node_highlight_id = source_node_id
        if edges is not None:
            self.edges_to_draw = edges
        self.edge_paths_to_draw = edge_paths

        self.temp_edge_points = temp_edge
        self.control_points_to_draw = (
            control_points if control_points is not None else []
        )
        if features is not None:
            self.features_to_draw = features
        if feature_statuses is not None:
            self.feature_statuses_to_draw = dict(feature_statuses or {})
        if feature_semantics is not None:
            self.feature_semantics_to_draw = dict(feature_semantics or {})
        self.selected_feature_id = selected_feature_id
        self.multi_selected_feature_ids = set(multi_selected_feature_ids or [])
        self.hover_feature_id = hover_feature_id
        if feature_matches is not None:
            self.feature_matches_to_draw = feature_matches
        self.selected_feature_match_id = selected_feature_match_id
        self.resize_handles_to_draw = resize_handles_data
        self.resize_handles_layer = resize_handles_layer
        self.resize_handles_scale = resize_handles_scale

        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        self._paint_pipeline.paint(self, event)

    def _view_aid_draw_context(self) -> CanvasViewAidDrawContext:
        return CanvasViewAidDrawContext(
            scale_factor=self.scale_factor,
            base_image=self._raster_surface.base_image,
        )

    def input_state(self) -> CanvasInputStateSnapshot:
        """Return immutable local pointer/profile state for diagnostics/tests."""

        return self._input_adapter.state_snapshot()

    def profile_line(self) -> tuple[QPointF, QPointF] | None:
        return self._input_adapter.profile_line()

    def mousePressEvent(self, event):
        self._input_adapter.mouse_press(event)

    def margin_press(self, event) -> None:
        """A press on the empty field around the image, sent by its owner.

        The left button drags the view from there: no tool starts outside
        the image, so the field is free for the most frequent navigation.
        """
        self._input_adapter.mouse_press(event, on_margin=True)

    def mouseMoveEvent(self, event):
        if not self._input_adapter.mouse_move(event):
            super().mouseMoveEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ParentChange and hasattr(self, "_pasteboard"):
            # QScrollArea.setWidget reparents the view into its viewport.
            self._pasteboard.bind()
        if event.type() == QEvent.Type.ShortcutOverride:
            event.ignore()
            self.frame_key_signal.emit(event)
            if event.isAccepted():
                return True
        if event.type() == QEvent.Type.ToolTip:
            tooltip = self._tooltip_presenter._authoring_tooltip_at(
                self, event.pos()
            ) or self._tooltip_presenter._cv_context_tooltip_at(self, event.pos())
            if tooltip:
                QToolTip.showText(event.globalPos(), tooltip, self)
                return True
            QToolTip.hideText()
        return super().event(event)

    def enterEvent(self, event):
        self.set_cursor_guides_global_point(QPointF(event.globalPosition()))
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.set_cursor_guides_global_point(None)
        self.mouse_leave_signal.emit()
        self.update()
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._interaction_overlay.sync_geometry()

    def moveEvent(self, event):
        super().moveEvent(event)
        # QScrollArea centres a Canvas smaller than its viewport; the scroll
        # values place it instead, as they place a larger one.
        self._pasteboard.place()
        # QScrollArea moves the Canvas under a stationary screen pointer.
        self._update_frame_fill_reveal()

    def focusOutEvent(self, event):
        self._input_adapter.focus_lost()
        super().focusOutEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._input_adapter.mouse_release(event):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if not self._input_adapter.key_press(event):
            super().keyPressEvent(event)

    def focusNextPrevChild(self, next):
        if self._input_adapter.contour_keyboard_enabled:
            return False
        return super().focusNextPrevChild(next)

    def keyReleaseEvent(self, event):
        if not self._input_adapter.key_release(event):
            super().keyReleaseEvent(event)

    def set_active_segment_line(self, p1: QPointF, p2: QPointF):
        current = self.active_segment_line
        if current is not None and tuple(current) == (QPointF(p1), QPointF(p2)):
            return
        self._view_aids.apply("active_segment_line", (p1, p2))
        self.update()
        self._publish_shared_overlay(
            "active_segment_line",
            self.active_segment_line,
        )

    def clear_active_segment_line(self):
        # The cursor shape clears the line on every pointer move away from a
        # contour vertex; with no line that meant two full repaints per move
        # in every pane (this one and the shared overlay publication).
        if self.active_segment_line is None:
            return
        self._view_aids.apply("active_segment_line", None)
        self.update()
        self._publish_shared_overlay("active_segment_line", None)

    def set_object_marquee_overlay(self, payload: object) -> None:
        """Set a pane-local pointer preview; it is never project state."""

        self._view_aids.apply("object_marquee", payload)
        self._interaction_overlay.repaint()

    def clear_object_marquee_overlay(self) -> None:
        self._view_aids.apply("object_marquee", {})
        self._interaction_overlay.repaint()

    def mouseDoubleClickEvent(self, event):
        # Once routed, consume the double click. QWidget's default handler
        # calls mousePressEvent again, which would complete a pending relation
        # at its source or start another polygon immediately after finishing.
        self._input_adapter.double_click(event)
        event.accept()

    def set_scale_factor(self, factor: float):
        """Sets the scale factor and updates the geometry for QScrollArea."""
        resolved_scale = CANVAS_ZOOM.clamp(factor)
        if resolved_scale == self.scale_factor:
            return
        self.scale_factor = resolved_scale
        self.zoom_preview_active = True
        self._zoom_settle_timer.start()
        self.resolved_interpolation = resolve_interpolation(
            self.interpolation_policy,
            self.scale_factor,
        )
        self._sync_content_size()
        self.update()
        self._sync_effective_cursor()
        self._interaction_overlay.update()
        self.publish_view_state()

    @contextmanager
    def defer_view_state_notifications(self):
        """Coalesce viewport mutations into one complete state publication."""

        self._view_state_notification_depth += 1
        try:
            yield
        finally:
            self._view_state_notification_depth -= 1
            if (
                self._view_state_notification_depth == 0
                and self._view_state_notification_pending
            ):
                self._view_state_notification_pending = False
                self.view_state_changed.emit(self.view_state())

    def publish_view_state(self) -> None:
        if self._view_state_notification_depth:
            self._view_state_notification_pending = True
            return
        self.view_state_changed.emit(self.view_state())

    @property
    def viewport_update_in_progress(self) -> bool:
        return self._view_state_notification_depth > 0

    def set_interpolation_policy(self, policy: str) -> None:
        resolved = resolve_interpolation(policy, self.scale_factor)
        self.interpolation_policy = str(policy).strip().lower()
        self.resolved_interpolation = resolved
        self.update()
        self.publish_view_state()
        self._publish_view_option("interpolation_policy", self.interpolation_policy)

    def set_pixel_grid_enabled(self, enabled: bool) -> None:
        self.pixel_grid_enabled = bool(enabled)
        self.update()
        self.publish_view_state()
        self._publish_view_option("pixel_grid_enabled", self.pixel_grid_enabled)

    def set_pixel_grid_values_enabled(self, enabled: bool) -> None:
        self.pixel_grid_values_enabled = bool(enabled)
        self.update()
        self.publish_view_state()
        self._publish_view_option(
            "pixel_grid_values_enabled",
            self.pixel_grid_values_enabled,
        )

    def set_display_image(
        self,
        image: QImage | None,
        *,
        active: bool,
    ) -> None:
        self._raster_surface.set_display_image(image, active=active)
        self.update()
        self.publish_view_state()

    def visible_display_image(self) -> QImage | None:
        """Return the raster currently painted as the pane base image.

        This is intentionally separate from presentation sampleability: UI
        previews such as the navigator may display a composite even when that
        composite cannot provide meaningful exact pixel values.
        """
        return self._raster_surface.visible_display_image()

    def _visible_image_for_sampling(self) -> QImage | None:
        """Compatibility alias for exact-pixel inspection callers."""
        return self.visible_display_image()

    def set_profile_line_mode(self, enabled: bool) -> None:
        self._input_adapter.set_profile_line_mode(enabled)

    def set_profile_line(
        self,
        line: tuple[QPointF, QPointF] | None,
    ) -> None:
        self._input_adapter.set_profile_line(line)
        self.update()

    def set_measurements(
        self,
        measurements: tuple[LineMeasurement, ...],
        selected_id: str,
    ) -> None:
        self._measurements = tuple(measurements)
        self._selected_measurement_id = str(selected_id or "")
        self.update()

    def measurement_state(self) -> tuple[tuple[LineMeasurement, ...], str]:
        return self._measurements, self._selected_measurement_id

    def measurement_at_canvas_position(self, position: QPointF) -> str:
        if not self._layer_visible("measurements"):
            return ""
        return self.profile_line_renderer.measurement_at_position(
            self._measurements,
            QPointF(position),
            scale=self.scale_factor,
        )

    def set_canvas_layer_state(self, state: CanvasLayerState) -> None:
        normalized = state.normalized()
        if normalized.layer_id not in self.canvas_layer_states:
            raise ValueError(f"Unknown selector canvas layer: {normalized.layer_id!r}")
        self.canvas_layer_states[normalized.layer_id] = normalized
        self.update()

    def set_canvas_layer_stack(self, stack: CanvasLayerStack) -> None:
        normalized = stack.normalized()
        self.canvas_layer_states = {
            state.layer_id: state for state in normalized.layers
        }
        self.update()

    def _layer_visible(self, layer_id: str) -> bool:
        return bool(self.canvas_layer_states[layer_id].visible)

    def layer_visible(self, layer_id: str) -> bool:
        return self._layer_visible(layer_id)

    def _layer_opacity(self, layer_id: str) -> float:
        return float(self.canvas_layer_states[layer_id].opacity)

    def layer_locked(self, layer_id: str) -> bool:
        return bool(self.canvas_layer_states[layer_id].locked)

    def view_state(self) -> dict[str, object]:
        return {
            "scale": float(self.scale_factor),
            "interpolation_policy": self.interpolation_policy,
            "interpolation": self.resolved_interpolation,
            "grid_enabled": bool(self.pixel_grid_enabled),
            "grid_visible": bool(
                self.pixel_grid_enabled
                and self.pixel_grid_renderer.grid_visible_for_scale(self.scale_factor)
            ),
            "grid_values_enabled": bool(self.pixel_grid_values_enabled),
            "display_transform_active": bool(self.display_transform_active),
        }

    def sizeHint(self) -> QSize:
        """Content size taking the scale into account, for QScrollArea to work correctly."""
        if self._raster_surface.inspection_active:
            pixmap = self._raster_surface.paint_pixmap()
            return QSize(
                max(1, covering_pixels(pixmap.width() * self.scale_factor)),
                max(1, covering_pixels(pixmap.height() * self.scale_factor)),
            )
        if self._raster_surface.has_source:
            return QSize(
                max(1, covering_pixels(self._raster_surface.width * self.scale_factor)),
                max(1, covering_pixels(self._raster_surface.height * self.scale_factor)),
            )
        return self.minimumSize()

    def _sync_content_size(self) -> None:
        """Resize immediately so scroll ranges and zoom anchors share one geometry."""

        target = self.sizeHint()
        if self.size() != target:
            self.resize(target)
            self._pasteboard.settle()

    def map_widget_to_canvas(self, point: QPointF) -> QPointF:
        """Converts widget coordinates to Canvas (pixmap) coordinates."""
        # Scrolling is done by QScrollArea; only the scale is taken into account here.
        return self.coordinate_mapper().widget_to_canvas(QPointF(point))

    def map_canvas_to_widget(self, point: QPointF) -> QPointF:
        """Converts Canvas (pixmap) coordinates to widget coordinates."""
        return self.coordinate_mapper().canvas_to_widget(QPointF(point))

    def set_cursor_guides_global_point(self, point: QPointF | None) -> None:
        """Track the pointer; repaint the scene only when frame reveal changes."""

        normalized = QPointF(point) if point is not None else None
        if normalized == self._cursor_guides_global_point:
            return
        self._cursor_guides_global_point = normalized
        self._update_frame_fill_reveal()
        synthetic_changed = False
        if (
            self._synthetic_cursor_active
            or self._cursor_guides_cursor_mode() == CURSOR_GUIDES_CURSOR_MODE_COUPLED
        ):
            synthetic_changed = self._sync_effective_cursor()
        # The overlay is translucent and covers the whole pane, so Qt repaints
        # the full scene under every update of it. Only the guides and the
        # synthetic cursor follow the pointer; without them a move has nothing
        # to redraw there (marquee and draft previews repaint on their own).
        if synthetic_changed or self._overlay_follows_pointer():
            self._interaction_overlay.update()

    def _overlay_follows_pointer(self) -> bool:
        return bool(self.cursor_guides_payload.get("enabled")) or self._synthetic_cursor_active

    def frame_fill_reveal_path(self) -> QPainterPath:
        """Resolve hover from this pane's current transform, never shared selection."""
        point = (
            self._cursor_guides_canvas_point()
            if self._selection_style.reveal_on_hover else None
        )
        self._frame_fill_reveal_path = frame_reveal_path(
            self.elements_to_draw if self._layer_visible("annotations") else {},
            self.features_to_draw if self._layer_visible("features") else {},
            point,
        )
        return self._frame_fill_reveal_path

    def _update_frame_fill_reveal(self) -> None:
        previous = self._frame_fill_reveal_path
        if self.frame_fill_reveal_path() != previous:
            self.update()

    def _set_cursor_guides_payload(self, payload: object) -> None:
        normalized = dict(payload or {})
        if normalized == self.cursor_guides_payload:
            return
        self.cursor_guides_payload = normalized
        self._sync_effective_cursor()
        self._interaction_overlay.repaint()

    def _cursor_guides_cursor_mode(self) -> str:
        return str(
            self.cursor_guides_payload.get(
                "cursor_mode",
                DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
            )
        )

    def _system_cursor_global_point(self) -> QPointF:
        return QPointF(QCursor.pos())

    def _cursor_guides_canvas_point(
        self,
        *,
        sample_system_cursor: bool = False,
    ) -> QPointF | None:
        global_point = self._cursor_guides_global_point
        if global_point is None:
            return None
        if (
            sample_system_cursor
            and self._cursor_guides_cursor_mode() == CURSOR_GUIDES_CURSOR_MODE_SYSTEM
            and self.underMouse()
        ):
            # The native cursor is composited independently from Qt paint events.
            # Sample it at paint time so guides use the freshest available point.
            global_point = self._system_cursor_global_point()
        global_origin = self.mapToGlobal(QPoint())
        local_point = global_point - QPointF(global_origin)
        return self.map_widget_to_canvas(local_point)

    def _cursor_guides_draw_payload(self) -> dict[str, object]:
        payload = dict(self.cursor_guides_payload)
        point = self._cursor_guides_canvas_point(sample_system_cursor=True)
        if point is None:
            payload.pop("point", None)
        else:
            payload["point"] = QPointF(point)
        payload["draw_cursor"] = self._synthetic_cursor_active
        return payload

    def _cursor_guides_bounds(self) -> QRectF:
        base_image = self._raster_surface.base_image
        if base_image is not None and not base_image.isNull():
            return QRectF(0, 0, base_image.width(), base_image.height())
        scale = max(0.05, float(self.scale_factor))
        return QRectF(0, 0, self.width() / scale, self.height() / scale)

    def _draw_interaction_overlay(self, painter: QPainter) -> None:
        if self._raster_surface.inspection_active:
            return
        scale = max(0.05, float(self.scale_factor))
        painter.scale(scale, scale)
        context = self._view_aid_draw_context()
        self._view_aids.draw_names(
            ("object_marquee", "region_draft"),
            painter,
            context=context,
        )
        if self.underMouse():
            self.cursor_guides_renderer.draw(
                painter,
                self._cursor_guides_draw_payload(),
                bounds=self._cursor_guides_bounds(),
                scale_factor=scale,
            )

    def set_custom_cursor(self, cursor_shape):
        """Set the tool cursor while preserving a temporary input override."""

        self._tool_cursor_shape = Qt.CursorShape(cursor_shape)
        if self._sync_effective_cursor():
            self._interaction_overlay.repaint()

    def set_input_cursor_override(self, cursor_shape) -> None:
        """Give pan/profile gestures temporary priority over the tool cursor."""

        previous = self._input_cursor_override
        self._input_cursor_override = (
            None if cursor_shape is None else Qt.CursorShape(cursor_shape)
        )
        if previous != self._input_cursor_override:
            self.cursor_action_hint.refresh_current()
        if self._sync_effective_cursor():
            self._interaction_overlay.repaint()

    def _nominal_cursor_shape(self) -> Qt.CursorShape:
        return (
            self._input_cursor_override
            if self._input_cursor_override is not None
            else self._tool_cursor_shape
        )

    def _should_draw_synthetic_cursor(self) -> bool:
        if (
            self._nominal_cursor_shape() != Qt.CursorShape.CrossCursor
            or self._cursor_guides_cursor_mode() != CURSOR_GUIDES_CURSOR_MODE_COUPLED
            or not self.cursor_guides_payload.get("enabled")
        ):
            return False
        point = self._cursor_guides_canvas_point()
        return bool(point is not None and self._cursor_guides_bounds().contains(point))

    def _sync_effective_cursor(self) -> bool:
        synthetic_cursor_active = self._should_draw_synthetic_cursor()
        cursor_shape = (
            Qt.CursorShape.BlankCursor
            if synthetic_cursor_active
            else self._nominal_cursor_shape()
        )
        synthetic_state_changed = (
            synthetic_cursor_active != self._synthetic_cursor_active
        )
        self._synthetic_cursor_active = synthetic_cursor_active
        if self.cursor().shape() != cursor_shape:
            self.setCursor(QCursor(cursor_shape))
        return synthetic_state_changed

    def wheelEvent(self, event):
        """Wheel zoom: the wheel controls the scale; Ctrl+wheel scrolls."""
        self.set_cursor_guides_global_point(QPointF(event.globalPosition()))
        try:
            modifiers = event.modifiers()
        except Exception:
            modifiers = Qt.KeyboardModifier.NoModifier
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            # Pass the event to the parent (QScrollArea) for scrolling
            event.ignore()
            return
        # Default zoom (without Ctrl)
        self.mouse_wheel_signal.emit(event)
        event.accept()
        # else removed: Ctrl scrolling is passed to QScrollArea
        # Keep the standard scrolling through QScrollArea (Ctrl is handled above)
        # super().wheelEvent(event)

    # A zoom change rescales the markup layers of the same content (a wheel
    # notch costs a few ms instead of a full paint); this long after the last
    # change of a spin or an animated zoom the markup is painted sharp.
    ZOOM_PREVIEW_GAP_MS = 150

    def _finish_zoom_preview(self) -> None:
        if self.zoom_preview_active:
            self.zoom_preview_active = False
            self.update()

    def set_selection_style(self, style: SelectionStyleSettings):
        """Applies the selection style to CanvasWidgetView and its renderers."""
        self._selection_style = style
        if self.element_renderer:
            self.element_renderer.set_style(style)
        if self.edge_renderer:
            self.edge_renderer.set_style(style)
        self.update()

    def selection_style(self) -> SelectionStyleSettings:
        """Return an owned style value for another Canvas projection."""

        return replace(self._selection_style)

    def set_frame_markup_highlight(self, element_ids) -> None:
        """Emphasize the regions of the current frame without selecting them."""
        identifiers = frozenset(str(value) for value in element_ids or () if value)
        if identifiers != self.frame_markup_highlight_ids:
            self.frame_markup_highlight_ids = identifiers
            self.update()

    def _repaint_selection_locator(self) -> None:
        bounds = self._selection_locator.take_repaint_bounds(
            elements=self.elements_to_draw,
            scale_factor=self.scale_factor,
        )
        if bounds is None:
            self.update()
        else:
            self.update(bounds.toAlignedRect())

    def start_selection_locator(self, element_id: str | None, *, pulse: bool = True):
        """Show a high-visibility locator for a panel/tree driven selection."""
        self._selection_locator.start(
            element_id,
            elements=self.elements_to_draw,
            pulse=pulse,
        )

    def selection_locator_widget_rect_for_element(
        self,
        element_id: str,
        *,
        include_pulse_extent: bool = False,
    ) -> QRectF | None:
        element = self.elements_to_draw.get(str(element_id or ""))
        if element is None:
            return None
        return self._selection_locator.widget_rect_for_element(
            element,
            scale_factor=self.scale_factor,
            include_pulse_extent=include_pulse_extent,
        )

    @staticmethod
    def _locator_jump_state(progress: float) -> tuple[float, int, float]:
        return CanvasSelectionLocator.jump_state(progress)

    def set_cv_overlay(
        self,
        base_size_w: int,
        base_size_h: int,
        roi_rect,
        mask_np,
        contours_list,
        color_bgr=(0, 255, 0),
    ):
        payload = self._view_aids.build_cv_overlay(
            base_size_w,
            base_size_h,
            roi_rect,
            mask_np,
            contours_list,
            color_bgr,
        )
        self.update()
        self._publish_shared_overlay("cv", payload)

    def clear_cv_overlay(self):
        self._view_aids.apply(
            "cv",
            (
                None,
                self.cv_overlay_alpha,
                self.cv_overlay_stroke_width,
                self.cv_overlay_fill,
            ),
        )
        self.update()
        self._publish_shared_overlay("cv", self._view_aids.payload("cv"))

    def set_action_cv_candidate_overlay(self, overlay):
        self._set_mapping_view_aid("action_cv", overlay)

    def clear_action_cv_candidate_overlay(self):
        self._set_mapping_view_aid("action_cv", {})

    def set_temporal_cv_overlay(self, overlay):
        self._set_mapping_view_aid("temporal_cv", overlay)

    def clear_temporal_cv_overlay(self):
        self._set_mapping_view_aid("temporal_cv", {})

    def set_component_evidence_overlay(self, overlay):
        self._set_mapping_view_aid("component_evidence", overlay)

    def clear_component_evidence_overlay(self):
        self._set_mapping_view_aid("component_evidence", {})

    def set_agent_preview_overlay(self, overlay):
        self._set_mapping_view_aid("agent_preview", overlay)

    def clear_agent_preview_overlay(self):
        self._set_mapping_view_aid("agent_preview", {})

    def set_region_draft_overlay(self, overlay: object) -> None:
        """Retain a draft only in this pane; drafts are never shared/exported."""
        if dict(overlay or {}) == self._view_aids.payload("region_draft"):
            return
        self._view_aids.apply("region_draft", overlay)
        self._interaction_overlay.repaint()

    def clear_region_draft_overlay(self) -> None:
        self.set_region_draft_overlay({})

    def _set_mapping_view_aid(self, name: str, overlay: object) -> None:
        self._view_aids.apply(name, overlay)
        payload = self._view_aids.payload(name)
        self.update()
        self._publish_shared_overlay(name, payload)
