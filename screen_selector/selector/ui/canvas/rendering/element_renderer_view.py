# canvas_mvc/views/element_renderer_view.py
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen, QBrush, QFont
from PySide6.QtCore import Qt, QRectF, QPointF

# from ....core.data_models.screen_element import ScreenElement # If typing is needed

import logging

logger = logging.getLogger(__name__)  # or 'canvas_mvc.view.element_renderer'
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)
from screen_selector.selector.application.agent_region_review import awaits_review
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.ui.canvas.rendering.dataset_presentation import (
    dataset_presentation,
)
from screen_selector.selector.ui.canvas.rendering.dataset_label_layout import (
    LabelCandidate,
    place_labels,
)
from ui_common.agent_glow import draw_unreviewed_dot
from ui_common.dataset_colors import dataset_color
from screen_selector.selector.ui.canvas.geometry_qt_adapter import (
    geometry_to_painter_path,
)
from screen_selector.selector.ui.canvas.rendering.frame_fill import fill_frame_path
from screen_selector.selector.ui.canvas.rendering.screen_space import screen_space
from screen_selector.selector.ui.canvas.dataset_nodes import dataset_nodes_for_scale
from screen_selector.selector.ui.canvas.rendering import raster_layer
from screen_selector.selector.ui.canvas.widgets.outlined_text import draw_outlined_line


# Screen pixels for the caption under a frame with CV processing.
CV_LABEL_WIDTH = 320.0


class ElementRendererView:
    def __init__(self):
        # Initialization with the default style
        self.style = SelectionStyleSettings()
        # Base styles (widths are set as base values before scaling)
        self.base_default_width = self.style.default_width
        self.base_selected_width = self.style.selected_width
        self.base_highlight_width = self.style.highlight_width
        self.base_phantom_width = self.style.highlight_width
        self.handle_base_width = 1.0
        self.default_color = QColor(self.style.default_color)
        self.selected_color = QColor(self.style.selected_color)
        self.highlight_color = QColor(self.style.highlight_color)
        self.phantom_color = QColor(255, 255, 0, 150)
        self.edge_color = (
            QColor(self.style.edge_color)
            if hasattr(self.style, "edge_color")
            else QColor("#FFD700")
        )
        self.dash_len_ratio = self.style.dash_len_ratio
        self.dash_gap_ratio = self.style.dash_gap_ratio
        self.default_brush = QBrush(QColor(100, 100, 100, 120))  # Semi-transparent gray
        self.font = QFont("Arial", 8)
        self._dataset_badge_placements = {}
        self._dataset_nodes = {}
        # Derived paint data, validated against the current geometry/font on
        # every use; it never replaces the element as the source of truth.
        self._shape_paths = {}
        self._label_sizes = {}
        self._label_sizes_key = None
        # Raster of the frames for an unchanged pane content (see draw_elements).
        self._layer = None
        self._layer_key = None
        self._layer_rect = None
        self._layer_scale = None
        self._layer_map = None
        self._last_inputs = None
        self._last_rows = None
        self._last_rect = None

    def set_style(self, style: SelectionStyleSettings):
        """Applies the selection style to the renderer."""
        self.style = style
        self.base_default_width = style.default_width
        self.base_selected_width = style.selected_width
        self.base_highlight_width = style.highlight_width
        self.base_phantom_width = style.highlight_width
        self.default_color = QColor(style.default_color)
        self.selected_color = QColor(style.selected_color)
        self.highlight_color = QColor(style.highlight_color)
        self.edge_color = QColor(style.edge_color)
        self.dash_len_ratio = style.dash_len_ratio
        self.dash_gap_ratio = style.dash_gap_ratio

    def _make_pen(
        self,
        color: QColor,
        base_width: float,
        style_line: Qt.PenStyle,
        dashed: bool = False,
        scale_factor: float = 1.0,
    ) -> QPen:
        # A fixed width in screen pixels or one that depends on the scale
        width = max(
            0.5,
            (
                base_width
                if self.style.fixed_thickness
                else base_width * float(scale_factor)
            ),
        )
        pen = QPen(color)
        pen.setWidthF(width)
        pen.setStyle(style_line)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setCosmetic(self.style.fixed_thickness)
        if dashed:
            # The pattern is fixed or proportional to the current width
            dash_len = self.dash_len_ratio * width
            gap_len = self.dash_gap_ratio * width
            pen.setDashPattern([dash_len, gap_len])
        return pen

    def draw_elements(
        self,
        painter: QPainter,
        elements_map: dict,
        selected_element_id: str = None,
        highlighted_element_ids: set = None,
        *,
        multi_selected_element_ids: set | None = None,
        cv_context_annotations: dict[str, str] | None = None,
        authoring_annotations: dict | None = None,
        scale_factor: float = 1.0,
        reveal_path: QPainterPath | None = None,
        exposed_rect: QRectF | None = None,
        viewport_rect: QRectF | None = None,
        zoom_preview: bool = False,
    ):
        """Draw the frames, or copy them from a layer while they are unchanged.

        Every frame costs several Qt calls, and on a window's backing store each
        is several times dearer than on an image; a dock-width change or a
        scroll repainted all of them. A second paint of the same content in the
        same projection keeps a layer of the visible part of the pane with a
        margin (``viewport_rect``, pane pixels); later paints copy it while the
        content is the same and the pane stays inside it. Paints whose content
        changes on every event (hover reveal, a dragged frame, a new projection)
        draw directly and never pay for the layer. Dataset captions are placed
        by the pane's viewport, so such frames always draw directly.
        """
        # The relation pass that follows reads the painter's font (its layer
        # key and captions); every path leaves the font a direct pass leaves.
        painter.setFont(self.font)
        arguments = dict(
            multi_selected_element_ids=multi_selected_element_ids,
            cv_context_annotations=cv_context_annotations,
            authoring_annotations=authoring_annotations,
            scale_factor=scale_factor,
            reveal_path=reveal_path,
        )
        rect = None
        if (viewport_rect is not None and not viewport_rect.isEmpty() and elements_map
                and painter.opacity() >= 1.0):
            ratio = painter.device().devicePixelRatioF()
            rect = raster_layer.device_aligned(viewport_rect, ratio)
            if raster_layer.device_pixels(rect, ratio) > raster_layer.MAX_PIXELS:
                rect = None
        if rect is None:
            self._drop_layer()
            self._last_inputs = self._last_rows = None
            return self._draw_elements_direct(painter, elements_map, selected_element_id,
                                              highlighted_element_ids, exposed_rect=exposed_rect, **arguments)
        inputs = (
            elements_map, selected_element_id, frozenset(highlighted_element_ids or ()),
            frozenset(multi_selected_element_ids or ()), frozenset(cv_context_annotations or ()),
            scale_factor, ratio, tuple(vars(self.style).items()), self.font.key(),
            int(painter.renderHints().value), QPainterPath(reveal_path) if reveal_path is not None else None,
        )
        if zoom_preview and self._preview(painter, elements_map, inputs, rect, scale_factor,
                                          authoring_annotations or {}):
            return
        previous = self._last_inputs
        cut = self._SCALE_INPUT
        zoom_step = (previous is not None and previous[0] is inputs[0] and previous[1:cut] == inputs[1:cut]
                     and previous[cut + 1:] == inputs[cut + 1:] and previous[cut] != inputs[cut])
        if zoom_preview or zoom_step:
            # Only the zoom changed: draw sharp into a layer (as costly as
            # drawing directly), so the next notch of a spin can rescale it.
            # A margin only when zooming out: zooming in shows less.
            rows = self._layer_rows(elements_map, authoring_annotations or {})
            if rows is not None:
                zooming_out = previous is not None and scale_factor < previous[cut]
                self._last_inputs, self._last_rows, self._last_rect = inputs, rows, rect
                bounds = raster_layer.layer_bounds(rect, ratio) if zoom_preview and zooming_out else rect
                self._render_layer(painter, bounds, ratio, (inputs[1:], rows),
                                   elements_map, selected_element_id, highlighted_element_ids, arguments)
                raster_layer.blit(painter, self._layer, self._layer_rect, rect, ratio, scale_factor)
                return
        previous, self._last_inputs = self._last_inputs, inputs
        rows = None
        # Same projection and view state: compare the frames themselves.
        if previous is not None and previous[0] is inputs[0] and previous[1:] == inputs[1:]:
            rows = self._layer_rows(elements_map, authoring_annotations or {})
        if rows is None:
            self._drop_layer()
            self._last_rows = None
            return self._draw_elements_direct(painter, elements_map, selected_element_id,
                                              highlighted_element_ids, exposed_rect=exposed_rect, **arguments)
        key = (inputs[1:], rows)
        previous_rect, self._last_rect = self._last_rect, rect
        if self._layer is None or key != self._layer_key:
            if rows != self._last_rows:
                self._drop_layer()
                self._last_rows = rows
                return self._draw_elements_direct(painter, elements_map, selected_element_id,
                                                  highlighted_element_ids, exposed_rect=exposed_rect,
                                                  **arguments)
            # Unchanged content: a margin only once the pane moves or resizes.
            bounds = rect if previous_rect == rect else raster_layer.layer_bounds(rect, ratio)
            self._render_layer(painter, bounds, ratio, key, elements_map,
                               selected_element_id, highlighted_element_ids, arguments)
        elif not self._layer_rect.contains(rect):
            self._render_layer(painter, raster_layer.layer_bounds(rect, ratio), ratio, key, elements_map,
                               selected_element_id, highlighted_element_ids, arguments)
        raster_layer.blit(painter, self._layer, self._layer_rect, rect, ratio, scale_factor)

    # Position of the zoom in ``inputs`` (after the projection).
    _SCALE_INPUT = 5

    def _preview(self, painter, elements_map, inputs, rect, scale, authoring) -> bool:
        """Rescale the layer of the same frames made at another zoom, if one covers the pane."""
        if self._layer is None or self._layer_map is not elements_map:
            return False
        cut = self._SCALE_INPUT - 1
        layer_inputs, layer_rows = self._layer_key
        if (layer_inputs[:cut] != inputs[1:self._SCALE_INPUT] or layer_inputs[cut + 1:] != inputs[self._SCALE_INPUT + 1:]
                or not raster_layer.can_preview(self._layer_rect, self._layer_scale, rect, scale,
                                                self._frames_bounds(layer_rows, min(scale, self._layer_scale)))
                or self._layer_rows(elements_map, authoring) != layer_rows):
            return False
        raster_layer.draw_rescaled(painter, self._layer, self._layer_rect, self._layer_scale)
        self._last_inputs, self._last_rows, self._last_rect = inputs, layer_rows, rect
        return True

    # Labels and badges reach this far past a frame, in pane pixels.
    LABEL_REACH = 220.0

    def _frames_bounds(self, rows, scale) -> QRectF | None:
        """Image area of the frames of ``rows`` with their labels' reach at ``scale``."""
        boxes = [row[2][1:5] for row in rows]  # the shape signature: (type, x1, y1, x2, y2, ...)
        if not boxes:
            return None
        reach = self.LABEL_REACH / scale
        left = min(min(box[0], box[2]) for box in boxes) - reach
        top = min(min(box[1], box[3]) for box in boxes) - reach
        right = max(max(box[0], box[2]) for box in boxes) + reach
        bottom = max(max(box[1], box[3]) for box in boxes) + reach
        return QRectF(left, top, right - left, bottom - top)

    def _layer_rows(self, elements_map, authoring):
        """What the frame pass reads of each frame, or ``None`` for dataset frames.

        Lists every input of ``_draw_elements_direct``: a new one must be
        added here, or a cached layer would show the frame as it was.
        """
        rows = []
        for element_id, element in elements_map.items():
            properties = getattr(element, "properties", None) or {}
            if properties.get("canvas_dataset_node") or dataset_presentation(element) is not None:
                return None
            gtype = getattr(element, "geometry_type", "rect")
            rows.append((
                element_id, id(element), self._shape_signature(element, gtype),
                getattr(element, "display_id", None), getattr(element, "name", None),
                getattr(element, "label", None), getattr(element, "id", None),
                is_selection_area(element), awaits_review(element),
                repr(authoring[element_id]) if element_id in authoring else None,
            ))
        return tuple(rows)

    def _render_layer(self, painter, layer_rect, ratio, key, elements_map, selected_element_id,
                      highlighted_element_ids, arguments):
        scale = max(0.001, float(arguments["scale_factor"] or 1.0))
        image, target = raster_layer.layer_painter(painter, layer_rect, ratio, scale)
        try:
            self._draw_elements_direct(
                target, elements_map, selected_element_id, highlighted_element_ids,
                exposed_rect=QRectF(layer_rect.x() / scale, layer_rect.y() / scale,
                                    layer_rect.width() / scale, layer_rect.height() / scale),
                **arguments)
        finally:
            target.end()
        self._layer, self._layer_key, self._layer_rect = image, key, layer_rect
        self._layer_scale, self._layer_map = scale, elements_map

    def _drop_layer(self):
        self._layer = self._layer_key = self._layer_rect = self._layer_scale = self._layer_map = None

    def _draw_elements_direct(
        self,
        painter: QPainter,
        elements_map: dict,
        selected_element_id: str = None,
        highlighted_element_ids: set = None,
        *,
        multi_selected_element_ids: set | None = None,
        cv_context_annotations: dict[str, str] | None = None,
        authoring_annotations: dict | None = None,
        scale_factor: float = 1.0,
        reveal_path: QPainterPath | None = None,
        exposed_rect: QRectF | None = None,
    ):
        """
        Draws all elements from elements_map.

        Frame widths and the dash parameter are scaled manually by scale_factor,
        while the geometry is scaled by the painter transform.

        ``exposed_rect`` is the repainted part of the pane in image
        coordinates. Frames whose shape and labels lie outside it are skipped;
        Qt would clip their pixels anyway.
        """
        elements_map = dataset_nodes_for_scale(elements_map, scale=scale_factor)
        if highlighted_element_ids is None:
            highlighted_element_ids = set()
        if multi_selected_element_ids is None:
            multi_selected_element_ids = set()
        if cv_context_annotations is None:
            cv_context_annotations = {}

        authoring_annotations = authoring_annotations or {}
        painter.setFont(self.font)
        self._dataset_badge_placements = {}
        # Derived only for this paint; do not retain state across revisions.
        dataset_presentation_cache = {}
        self._dataset_presentation_cache = dataset_presentation_cache
        dataset_candidates = []
        dataset_badges = []
        device_viewport = painter.viewport()
        viewport = (
            float(device_viewport.left()) + 2.0,
            float(device_viewport.top()) + 2.0,
            max(0.0, float(device_viewport.width()) - 4.0),
            max(0.0, float(device_viewport.height()) - 4.0),
        )
        badge_font = QFont(self.font)
        badge_font.setPointSizeF(9.0)
        badge_font.setBold(True)
        painter.save()
        painter.setFont(badge_font)
        metrics = painter.fontMetrics()
        for element_id, element in elements_map.items():
            if element.properties.get("canvas_dataset_node"):
                continue
            info = dataset_presentation(element)
            dataset_presentation_cache[element_id] = info
            if info is None or is_selection_area(element):
                continue
            anchor = painter.worldTransform().mapRect(
                QRectF(
                    float(element.x1),
                    float(element.y1),
                    float(element.width),
                    float(element.height),
                )
            )
            priority = (
                2
                if element_id == selected_element_id
                else (1 if element_id in highlighted_element_ids else 0)
            )
            intersects_viewport = (
                anchor.left() < viewport[0] + viewport[2]
                and viewport[0] < anchor.right()
                and anchor.top() < viewport[1] + viewport[3]
                and viewport[1] < anchor.bottom()
            )
            if not intersects_viewport and priority <= 0:
                dataset_candidates.append(
                    LabelCandidate(
                        str(element_id),
                        (anchor.left(), anchor.top(), anchor.width(), anchor.height()),
                        (0.0, 0.0),
                        (0.0, 0.0),
                        priority,
                    )
                )
                continue
            full_lines = info.caption.splitlines()
            compact = info.compact_caption
            full_size = (
                max(metrics.horizontalAdvance(line) for line in full_lines) + 12.0,
                metrics.height() * len(full_lines) + 8.0,
            )
            compact_size = (
                metrics.horizontalAdvance(compact) + 12.0,
                metrics.height() + 8.0,
            )
            dataset_candidates.append(
                LabelCandidate(
                    str(element_id),
                    (anchor.left(), anchor.top(), anchor.width(), anchor.height()),
                    full_size,
                    compact_size,
                    priority,
                )
            )
        painter.restore()
        self._dataset_badge_placements = {
            item.key: item for item in place_labels(dataset_candidates, viewport)
        }

        # Build the pens taking scale_factor into account
        default_pen = self._make_pen(
            self.default_color,
            self.base_default_width,
            Qt.PenStyle.SolidLine,
            scale_factor=scale_factor,
        )
        selected_pen = self._make_pen(
            self.selected_color,
            self.base_selected_width,
            Qt.PenStyle.SolidLine,
            scale_factor=scale_factor,
        )
        highlight_pen = self._make_pen(
            self.highlight_color,
            self.base_highlight_width,
            Qt.PenStyle.DashLine,
            dashed=True,
            scale_factor=scale_factor,
        )
        multi_selected_pen = self._make_pen(
            QColor("#38BDF8"),
            self.base_highlight_width,
            Qt.PenStyle.DashLine,
            dashed=True,
            scale_factor=scale_factor,
        )
        multi_selected_brush = QBrush(QColor(56, 189, 248, 34))
        reveal_bounds = (
            reveal_path.boundingRect()
            if reveal_path is not None and not reveal_path.isEmpty()
            else None
        )
        scale = max(0.001, float(scale_factor or 1.0))
        label_metrics = painter.fontMetrics()
        label_ascent = float(label_metrics.ascent())
        label_sizes_key = (
            painter.font().key(),
            painter.device().logicalDpiY(),
            painter.device().devicePixelRatioF(),
        )
        if label_sizes_key != self._label_sizes_key or len(self._label_sizes) > 8192:
            self._label_sizes = {}
            self._label_sizes_key = label_sizes_key
        label_sizes = self._label_sizes
        widest_pen = max(
            self.base_default_width + 1.8,
            self.base_selected_width + 3.0,
            self.base_highlight_width,
            4.5,
        )
        # Strokes are either cosmetic (screen px) or scaled with the zoom.
        frame_margin = (
            widest_pen / scale if self.style.fixed_thickness else widest_pen * scale
        ) + 4.0 / scale
        previous_paths = self._shape_paths
        shape_paths = self._shape_paths = {}

        self._dataset_nodes = {}
        for element_id, element in elements_map.items():
            if element.properties.get("canvas_dataset_node"):
                from screen_selector.selector.ui.canvas.dataset_nodes import (
                    draw_dataset_node,
                )

                draw_dataset_node(painter, element, scale=scale_factor)
                if not element.properties.get("canvas_dataset_anchor"):
                    self._dataset_nodes[element_id] = element
                continue
            dataset_info = dataset_presentation_cache.get(element_id)
            is_multi_selected = element_id in multi_selected_element_ids
            rect = QRectF(
                float(element.x1),
                float(element.y1),
                float(element.width),
                float(element.height),
            )

            current_pen = default_pen
            if element_id == selected_element_id:
                current_pen = selected_pen
            elif is_multi_selected:
                current_pen = multi_selected_pen
            elif element_id in highlighted_element_ids:
                current_pen = highlight_pen

            current_brush = self.default_brush
            if is_multi_selected:
                current_brush = multi_selected_brush
            if is_selection_area(element):
                area_color = QColor("#0F766E")
                area_color.setAlpha(170)
                current_pen = self._make_pen(
                    area_color,
                    self.base_highlight_width,
                    Qt.PenStyle.DashLine,
                    dashed=True,
                    scale_factor=scale_factor,
                )
                if element_id == selected_element_id:
                    # A Selection Area is a geometry-only structural container,
                    # not a CV ROI.  Keep its active state in the structural
                    # teal palette instead of borrowing the red CV/ROI state.
                    current_pen = self._make_pen(
                        QColor("#2DD4BF"),
                        self.base_selected_width,
                        Qt.PenStyle.SolidLine,
                        scale_factor=scale_factor,
                    )
                elif is_multi_selected:
                    current_pen = multi_selected_pen
                elif element_id in highlighted_element_ids:
                    current_pen = highlight_pen
                current_brush = QBrush(QColor(15, 118, 110, 38))
                if is_multi_selected:
                    current_brush = multi_selected_brush

            if dataset_info is not None and not is_selection_area(element):
                # Keep the dataset hue visible in every interaction state. The
                # black selected underlay and blue multi-selection cue remain
                # independent, so selection semantics are still obvious.
                dataset_frame = (
                    dataset_color(dataset_info.dataset_id)
                    if dataset_info.dataset_id
                    else QColor("#A855F7")
                )
                dataset_frame.setAlpha(235)
                dataset_fill = QColor(dataset_frame)
                dataset_fill.setAlpha(30)
                dataset_pen_style = (
                    Qt.PenStyle.DashDotLine
                    if dataset_info.imported
                    else Qt.PenStyle.DotLine
                )
                if element_id == selected_element_id:
                    dataset_width = self.base_selected_width
                elif is_multi_selected:
                    dataset_width = self.base_highlight_width
                elif element_id in highlighted_element_ids:
                    dataset_width = max(
                        self.base_highlight_width, self.base_default_width + 1.8
                    )
                    dataset_fill.setAlpha(70)
                else:
                    dataset_width = max(1.8, self.base_default_width + 0.8)
                current_pen = self._make_pen(
                    dataset_frame,
                    dataset_width,
                    dataset_pen_style,
                    # Preserve Qt's dash-dot/dot pattern; _make_pen's custom
                    # two-part dash would turn it into an ordinary dashed ROI.
                    dashed=False,
                    scale_factor=scale_factor,
                )
                current_brush = dataset_fill

            gtype = getattr(element, "geometry_type", "rect")

            authoring = authoring_annotations.get(element_id, {})
            display_text = (
                getattr(element, "display_id", None)
                or getattr(element, "name", None)
                or getattr(element, "label", None)
            )
            if not display_text and hasattr(element, "id") and element.id:
                display_text = str(element.id)[:8]
            if not display_text:
                display_text = "?"
            if authoring.get("foreign"):
                display_text = "\u2197 " + str(display_text)
            display_text = str(display_text)
            label_size = label_sizes.get(display_text)
            if label_size is None:
                label_size = label_sizes[display_text] = QRectF(
                    label_metrics.boundingRect(display_text)
                )
            cv_label = authoring.get("cv_label", "")

            signature = self._shape_signature(element, gtype)
            shape_key = getattr(element, "id", None)
            cached_shape = previous_paths.get(shape_key)
            if cached_shape is not None and cached_shape[0] == signature:
                shape_paths[shape_key] = cached_shape

            if exposed_rect is not None and dataset_info is None:
                # Labels are screen-sized and anchored at the frame corners.
                right = max(
                    rect.right() + frame_margin,
                    rect.left() + (label_size.width() + 8.0) / scale,
                    rect.left() + (CV_LABEL_WIDTH / scale if cv_label else 0.0),
                )
                bottom = max(
                    rect.bottom() + frame_margin + (22.0 / scale if cv_label else 0.0),
                    rect.top() + (label_size.height() + 8.0) / scale,
                )
                top = rect.top() - frame_margin - 12.0 / scale
                if (
                    right < exposed_rect.left()
                    or rect.left() - frame_margin > exposed_rect.right()
                    or bottom < exposed_rect.top()
                    or top > exposed_rect.bottom()
                ):
                    continue

            if authoring.get("foreign"):
                color = current_pen.color()
                color.setAlpha(105)
                current_pen.setColor(color)
                current_brush = QBrush(Qt.BrushStyle.NoBrush)

            if reveal_bounds is not None:
                shape = self._shape_path(shape_key, element, signature)
                fill_frame_path(
                    painter, shape, current_brush,
                    # Subtracting a distant hover mask cannot change the fill.
                    reveal_path if reveal_bounds.intersects(
                        shape.boundingRect()
                    ) else None,
                )
                current_brush = QBrush(Qt.BrushStyle.NoBrush)

            if element_id == selected_element_id:
                selection_underlay_pen = self._make_pen(
                    QColor(0, 0, 0, 210),
                    max(self.base_selected_width + 3.0, 4.5),
                    Qt.PenStyle.SolidLine,
                    scale_factor=scale_factor,
                )
                painter.setPen(selection_underlay_pen)
                painter.setBrush(current_brush)
                self._draw_element_shape(painter, element, rect, gtype)
                painter.setPen(current_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                self._draw_element_shape(painter, element, rect, gtype)
            else:
                painter.setPen(current_pen)
                painter.setBrush(current_brush)
                self._draw_element_shape(painter, element, rect, gtype)

            if is_multi_selected and element_id == selected_element_id:
                painter.setPen(multi_selected_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                self._draw_element_shape(painter, element, rect, gtype)
            elif (
                dataset_info is not None
                and is_multi_selected
                and not is_selection_area(element)
            ):
                # Multi-selection remains an independent blue cue layered over
                # the dataset-specific frame.
                painter.setPen(multi_selected_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                self._draw_element_shape(painter, element, rect, gtype)

            # Drawing the element ID
            painter.setPen(QColor("#FFFFFF"))  # White color for text

            with screen_space(painter) as transform:
                # Top-left placement at the baseline: a rectangle-aligned
                # drawText lays the text out again and costs 2-3 times more.
                origin = transform.map(rect.topLeft())
                painter.drawText(origin + QPointF(2.0, 2.0 + label_ascent), display_text)

            placement = self._dataset_badge_placements.get(str(element_id))
            if (
                dataset_info is not None
                and not is_selection_area(element)
                and placement is not None
                and placement.visible
            ):
                dataset_badges.append((element, dataset_info))

            if cv_label:
                with screen_space(painter) as transform:
                    origin = transform.map(rect.bottomLeft())
                    font = QFont(self.font)
                    font.setPixelSize(10)
                    place = QRectF(origin.x(), origin.y() + 2, CV_LABEL_WIDTH, 16)
                    if authoring.get("cv_named"):
                        # Which processing belongs to which region has to be readable.
                        font.setPixelSize(12)
                        font.setWeight(QFont.Weight.DemiBold)
                        draw_outlined_line(painter, place, cv_label, font)
                    else:
                        painter.setFont(font)
                        painter.setPen(self.highlight_color)
                        painter.drawText(
                            place,
                            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                            "CV · " + cv_label,
                        )

            if awaits_review(element):
                with screen_space(painter) as transform:
                    draw_unreviewed_dot(painter, transform.map(rect.topRight()))

            if element_id in cv_context_annotations and not is_selection_area(element):
                self._draw_cv_badge(
                    painter,
                    element,
                    scale_factor=scale_factor,
                )

        # All captions go above all shapes, including later overlapping frames.
        for element, info in dataset_badges:
            self._draw_dataset_badge(
                painter,
                element,
                info.caption,
                (
                    dataset_color(info.dataset_id)
                    if info.dataset_id
                    else QColor("#A855F7")
                ),
                scale_factor=scale_factor,
            )

        # The cache is intentionally paint-scoped; callers may mutate element
        # properties before the next draw.
        self._dataset_presentation_cache = None

    @staticmethod
    def cv_badge_rect(element, *, scale_factor: float = 1.0) -> QRectF:
        """Return the badge hit box in unscaled canvas coordinates."""

        scale = max(0.001, float(scale_factor or 1.0))
        bounds = QRectF(
            float(element.x1),
            float(element.y1),
            float(element.width),
            float(element.height),
        )
        badge_width = 12.0 / scale
        badge_height = 7.5 / scale
        gap = 2.0 / scale
        return QRectF(
            bounds.right() - badge_width,
            bounds.top() - badge_height - gap,
            badge_width,
            badge_height,
        )

    def _draw_cv_badge(
        self,
        painter: QPainter,
        element,
        *,
        scale_factor: float,
    ) -> None:
        badge_rect = self.cv_badge_rect(element, scale_factor=scale_factor)
        with screen_space(painter) as transform:
            badge_font = QFont(self.font)
            badge_font.setBold(True)
            badge_font.setPixelSize(5)
            painter.setFont(badge_font)
            painter.setPen(self.selected_color)
            painter.drawText(transform.mapRect(badge_rect), Qt.AlignmentFlag.AlignCenter, "ROI")

    def _draw_dataset_badge(
        self,
        painter: QPainter,
        element,
        caption: str,
        color: QColor,
        *,
        scale_factor: float,
    ) -> None:
        from screen_selector.selector.ui.canvas.rendering.dataset_badge import (
            draw_dataset_badge,
        )

        info = (self._dataset_presentation_cache or {}).get(getattr(element, "id", ""))
        if info is None:
            info = dataset_presentation(element)
        placement = self._dataset_badge_placements.get(str(getattr(element, "id", "")))
        draw_dataset_badge(
            painter,
            QRectF(
                float(element.x1),
                float(element.y1),
                float(element.width),
                float(element.height),
            ),
            caption,
            color,
            self.font,
            compact_caption=info.compact_caption if info is not None else None,
            placement=placement,
        )

    def dataset_node_at(self, point, *, scale_factor=None):
        nodes = self._dataset_nodes
        if scale_factor is not None:
            nodes = dataset_nodes_for_scale(nodes, scale=scale_factor)
        for element in nodes.values():
            if QRectF(element.x1, element.y1, element.width, element.height).contains(
                point
            ):
                return element.properties["canvas_dataset_edges"][0]
        return ""

    def dataset_badge_at(self, point):
        from screen_selector.selector.ui.canvas.rendering.dataset_badge import (
            dataset_badge_hit_test,
        )

        return dataset_badge_hit_test(self._dataset_badge_placements, point)

    @staticmethod
    def _shape_signature(element, gtype: str):
        """Everything the drawn outline depends on, read without validation."""
        points = getattr(element, "geometry_data", None)
        return (
            gtype,
            element.x1,
            element.y1,
            element.x2,
            element.y2,
            tuple(map(tuple, points)) if points else None,
            getattr(element, "_geometry_closed", None),
        )

    def _shape_path(self, element_id, element, signature=None) -> QPainterPath:
        """Reuse the validated outline while the element geometry is unchanged.

        Building Geometry V1 for every frame on every paint cost more than the
        drawing itself on crowded images.
        """
        if signature is None:
            signature = self._shape_signature(
                element, getattr(element, "geometry_type", "rect")
            )
        cached = self._shape_paths.get(element_id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        path = geometry_to_painter_path(element.geometry_v1)
        self._shape_paths[element_id] = (signature, path)
        return path

    def _draw_element_shape(self, painter: QPainter, element, rect: QRectF, gtype: str):
        try:
            painter.drawPath(self._shape_path(getattr(element, "id", None), element))
        except (TypeError, ValueError, AttributeError):
            logger.exception(
                "Element geometry contract failed during render; using bbox diagnostic fallback."
            )
            painter.drawRect(rect)

    def draw_resize_handles(
        self, painter: QPainter, handles_rects: dict, *,
        scale_factor: float, handles_scale: float,
    ):
        """Keep handle centers in image space and sizes in screen pixels.

        A shared projection can outlive a zoom step or be painted in another pane.
        Its rectangles therefore carry the scale at which they were computed.
        """
        if not handles_rects:
            return

        handle_pen = QPen(QColor("#000000"), self.handle_base_width)
        handle_pen.setCosmetic(True)
        painter.setPen(handle_pen)

        size_ratio = handles_scale / scale_factor
        for handle_type, rect in handles_rects.items():
            # Handle colors: polygon/path vertices are yellow, the active vertex is orange, frame handles are white
            if isinstance(handle_type, tuple) and handle_type:
                if handle_type[0] == "vertex_active":
                    painter.setBrush(QBrush(QColor("#FFA500")))
                elif handle_type[0] == "vertex":
                    painter.setBrush(QBrush(QColor("#FFD700")))
                else:
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
            else:
                painter.setBrush(QBrush(QColor("#FFFFFF")))
            target = QRectF(0, 0, rect.width() * size_ratio, rect.height() * size_ratio)
            target.moveCenter(rect.center())
            painter.drawRect(target)
