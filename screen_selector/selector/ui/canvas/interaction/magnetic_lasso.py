"""Edge-aware path tracking for the Selector magnetic lasso tool."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, replace
from enum import StrEnum
from time import perf_counter

import numpy as np
from PySide6.QtCore import QCoreApplication, QPointF
from PySide6.QtGui import QImage

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (
    CanvasPixelInputToken,
    CanvasPixelLayer,
)
from screen_selector.selector.application.mode_status_hints import mode_status_message


@dataclass(frozen=True, slots=True)
class MagneticLassoOptions:
    """Photoshop-style edge detection controls in image pixels."""

    width: int = 18
    contrast: int = 20
    frequency: int = 57

    def __post_init__(self) -> None:
        object.__setattr__(self, "width", max(1, min(256, int(self.width))))
        object.__setattr__(self, "contrast", max(1, min(100, int(self.contrast))))
        object.__setattr__(self, "frequency", max(0, min(100, int(self.frequency))))

    @property
    def anchor_spacing(self) -> float:
        # Adobe exposes Frequency as a relative 0..100 control.  A higher value
        # means more fastening points, hence a smaller travel distance here.
        return float(max(8, round(96 - (self.frequency * 0.88))))


@dataclass(frozen=True, slots=True)
class MagneticLassoInput:
    image: QImage
    token: CanvasPixelInputToken


class MagneticLassoUnavailableCode(StrEnum):
    EDGE_NOT_FOUND = "edge_not_found"
    SEARCH_BUDGET_EXCEEDED = "search_budget_exceeded"
    MEMORY_BUDGET_EXCEEDED = "memory_budget_exceeded"
    TIME_BUDGET_EXCEEDED = "time_budget_exceeded"
    CANCELLED = "cancelled"
    NO_PATH = "no_path"


@dataclass(frozen=True, slots=True)
class MagneticLassoUnavailable:
    code: MagneticLassoUnavailableCode
    message: str


class MagneticLassoPathUnavailable(RuntimeError):
    def __init__(self, unavailable: MagneticLassoUnavailable) -> None:
        super().__init__(unavailable.message)
        self.unavailable = unavailable


@dataclass(frozen=True, slots=True)
class MagneticLassoBudget:
    max_image_pixels: int = 16_777_216
    max_search_pixels: int = 120_000
    max_memory_bytes: int = 32 * 1024 * 1024
    max_search_ms: float = 80.0
    max_expanded_nodes: int = 120_000

    def __post_init__(self) -> None:
        for field_name in (
            "max_image_pixels",
            "max_search_pixels",
            "max_memory_bytes",
            "max_expanded_nodes",
        ):
            value = int(getattr(self, field_name))
            if value <= 0:
                raise ValueError(f"{field_name} must be positive")
            object.__setattr__(self, field_name, value)
        if float(self.max_search_ms) <= 0.0:
            raise ValueError("max_search_ms must be positive")
        object.__setattr__(self, "max_search_ms", float(self.max_search_ms))


@dataclass(slots=True)
class MagneticLassoCancellation:
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


def resolve_magnetic_lasso_input(
    owner,
    *,
    expected_token: CanvasPixelInputToken | None = None,
) -> MagneticLassoInput | None:
    """Resolve exact, canvas-mapped Material pixels through the shared owner."""

    canvas = getattr(owner, "canvas_controller", None)
    resolver = getattr(canvas, "canvas_pixel_source_resolver", None)
    if resolver is None:
        resolver = getattr(
            getattr(owner, "main_window_logic", None),
            "canvas_pixel_source_resolver",
            None,
        )
    resolve = getattr(resolver, "resolve", None)
    if not callable(resolve):
        report_source_required(
            owner,
            QCoreApplication.translate(
                "SelectorMessages",
                "Магнитное лассо недоступно: не подключён источник пикселей Canvas.",
            ),
        )
        return None

    resolution = resolve(
        CanvasPixelLayer.MATERIAL,
        canvas_view=getattr(owner, "view", None),
        require_canvas_mapping=True,
    )
    if not bool(getattr(resolution, "available", False)):
        report_source_required(
            owner,
            str(getattr(resolution, "error_message", "") or "")
            or QCoreApplication.translate(
                "SelectorMessages",
                "Магнитному лассо нужно точное изображение на холсте.",
            ),
        )
        return None
    token = resolution.input_token
    if expected_token is not None and token != expected_token:
        report_source_required(
            owner,
            QCoreApplication.translate(
                "SelectorMessages",
                "Изображение изменилось; незавершённое магнитное лассо отменено.",
            ),
        )
        return None
    source = getattr(resolution, "source", None)
    image = getattr(source, "image", None)
    if not isinstance(image, QImage) or image.isNull():
        report_source_required(owner)
        return None
    # QImage's shared copy keeps the raster alive without copying every pixel
    # on each pointer event. The session owns its independently computed edges.
    return MagneticLassoInput(QImage(image), token)


def options_for_controller(owner) -> MagneticLassoOptions:
    canvas = getattr(owner, "canvas_controller", None)
    getter = getattr(canvas, "magnetic_lasso_options", None)
    if not callable(getter):
        raise RuntimeError("Canvas magnetic-lasso options owner is not installed")
    options = getter()
    if not isinstance(options, MagneticLassoOptions):
        raise TypeError("Canvas magnetic-lasso options owner returned an invalid value")
    return options


def report_source_required(owner, message: str = "") -> None:
    message = str(message or QCoreApplication.translate(
        "SelectorMessages",
        "Магнитному лассо нужно изображение на холсте.",
    ))
    main_window = getattr(owner, "main_window_logic", None)
    updater = getattr(main_window, "update_status_bar", None)
    if callable(updater):
        updater(message)


def report_magnetic_lasso_status(
    owner, unavailable: MagneticLassoUnavailable | None
) -> None:
    if unavailable is None:
        message = mode_status_message(owner.region_draft.context.spec.mode.value)
    elif unavailable.code is MagneticLassoUnavailableCode.EDGE_NOT_FOUND:
        message = QCoreApplication.translate(
            "MagneticLasso",
            "Край не найден. Подведите курсор ближе к границе или уменьшите контраст в параметрах лассо.",
        )
    elif unavailable.code is MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED:
        message = QCoreApplication.translate(
            "MagneticLasso",
            "Магнитному лассо не хватает памяти для этого изображения или участка.",
        )
    else:
        message = QCoreApplication.translate(
            "MagneticLasso",
            "Не удалось продолжить магнитное лассо. Подведите курсор ближе к последней опорной точке.",
        )
    report_source_required(owner, message)


@dataclass(slots=True)
class MagneticLassoSession:
    """Incremental live-wire path with automatic and manual fastening points."""

    edge_strength: np.ndarray
    options: MagneticLassoOptions
    anchor_points: list[QPointF]
    segments: list[list[QPointF]]
    preview_points: list[QPointF]
    cursor_point: QPointF
    close_requested: bool = False
    input_token: CanvasPixelInputToken | None = None
    budget: MagneticLassoBudget = MagneticLassoBudget()
    cancellation: MagneticLassoCancellation | None = None
    last_unavailable: MagneticLassoUnavailable | None = None

    @classmethod
    def begin(
        cls,
        image: QImage,
        start: QPointF,
        options: MagneticLassoOptions | None = None,
        *,
        input_token: CanvasPixelInputToken | None = None,
        budget: MagneticLassoBudget | None = None,
        cancellation: MagneticLassoCancellation | None = None,
    ) -> "MagneticLassoSession":
        resolved_budget = budget or MagneticLassoBudget()
        if int(image.width()) * int(image.height()) > resolved_budget.max_image_pixels:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED,
                    "Magnetic-lasso image exceeds the pixel budget.",
                )
            )
        resolved_cancellation = cancellation or MagneticLassoCancellation()
        edge_strength = _edge_strength(
            image, budget=resolved_budget, cancellation=resolved_cancellation
        )
        height, width = edge_strength.shape
        options = options or MagneticLassoOptions()
        cursor = _clamp_point(start, width, height)
        first = _snap_to_edge(edge_strength, cursor, options)
        return cls(
            edge_strength=edge_strength,
            options=options,
            anchor_points=[first],
            segments=[],
            preview_points=[],
            cursor_point=cursor,
            input_token=input_token,
            budget=resolved_budget,
            cancellation=resolved_cancellation,
        )

    @property
    def detection_radius(self) -> int:
        return int(self.options.width)

    def update_preview(
        self,
        cursor: QPointF,
        *,
        close_radius: float = 12.0,
        allow_auto_anchor: bool = True,
    ) -> tuple[QPointF, ...]:
        height, width = self.edge_strength.shape
        self.cursor_point = _clamp_point(cursor, width, height)
        if (
            len(self.anchor_points) > 1
            and self.anchor_points[-1] == self.anchor_points[0]
        ):
            # Clicking the start fixes the closing segment. Keep it available
            # for Apply until the user explicitly undoes that anchor.
            self.close_requested = True
            return tuple(self.points())
        first = self.anchor_points[0]
        can_close = len(self.anchor_points) >= 2 or bool(self.segments)
        self.close_requested = bool(
            can_close
            and _distance(self.cursor_point, first) <= max(0.0, float(close_radius))
        )
        try:
            target = (
                QPointF(first)
                if self.close_requested
                else _snap_to_edge(
                    self.edge_strength,
                    self.cursor_point,
                    self.options,
                )
            )
            self.preview_points = _least_cost_path(
                self.edge_strength,
                self.anchor_points[-1],
                target,
                self.options,
                budget=self.budget,
                cancellation=self.cancellation,
            )
            self.last_unavailable = None
        except MagneticLassoPathUnavailable as exc:
            self.preview_points = []
            self.close_requested = False
            self.last_unavailable = exc.unavailable
            return tuple(self.points())
        if allow_auto_anchor and not self.close_requested:
            self._commit_automatic_anchors()
        return tuple(self.points())

    def _commit_automatic_anchors(self) -> None:
        # Measure travel along the edge, not the chord or mouse-event spacing.
        # Leave the last partial segment live so the cursor can still steer it.
        segment_start = 0
        travelled = 0.0
        for index in range(1, len(self.preview_points)):
            travelled += _distance(
                self.preview_points[index - 1], self.preview_points[index]
            )
            if travelled >= self.options.anchor_spacing:
                segment = self.preview_points[segment_start : index + 1]
                self.segments.append(segment)
                self.anchor_points.append(QPointF(segment[-1]))
                segment_start = index
                travelled = 0.0
        if segment_start:
            self.preview_points = self.preview_points[segment_start:]

    def commit_at(self, cursor: QPointF, *, close_radius: float = 12.0) -> bool:
        self.update_preview(
            cursor,
            close_radius=close_radius,
            allow_auto_anchor=False,
        )
        return self.commit_preview()

    def commit_preview(self) -> bool:
        if self.last_unavailable is not None or len(self.preview_points) < 2:
            return False
        segment = [QPointF(point) for point in self.preview_points]
        self.segments.append(segment)
        endpoint = QPointF(segment[-1])
        if _distance(self.anchor_points[-1], endpoint) > 0.0:
            self.anchor_points.append(endpoint)
        self.preview_points = []
        return True

    def undo_anchor(self, *, close_radius: float = 12.0) -> bool:
        if len(self.anchor_points) <= 1 or not self.segments:
            return False
        cursor = QPointF(self.cursor_point)
        self.segments.pop()
        self.anchor_points.pop()
        self.preview_points = []
        self.close_requested = False
        self.update_preview(
            cursor,
            close_radius=close_radius,
            allow_auto_anchor=False,
        )
        return True

    def adjust_width(self, delta: int, *, close_radius: float = 12.0) -> int:
        self.options = replace(self.options, width=self.options.width + int(delta))
        self.update_preview(
            self.cursor_point,
            close_radius=close_radius,
            allow_auto_anchor=False,
        )
        return self.options.width

    def points(self) -> list[QPointF]:
        points: list[QPointF] = []
        for segment in self.segments:
            _extend_without_duplicate(points, segment)
        if not points and self.anchor_points:
            points.append(QPointF(self.anchor_points[0]))
        _extend_without_duplicate(points, self.preview_points)
        return points


def _edge_strength(
    image: QImage,
    *,
    budget: MagneticLassoBudget,
    cancellation: MagneticLassoCancellation,
) -> np.ndarray:
    if not isinstance(image, QImage) or image.isNull():
        raise ValueError("Magnetic lasso requires a non-null QImage.")
    width = int(image.width())
    height = int(image.height())
    if width <= 0 or height <= 0:
        raise ValueError("Magnetic lasso image has no pixels.")
    # Bound NumPy working memory before allocating the edge map. Raster input
    # and Qt format conversion are separately bounded by max_image_pixels.
    working_rows = (budget.max_memory_bytes - width * height) // (width * 32)
    if working_rows < 3:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED,
                "Magnetic-lasso edge map exceeds the memory budget.",
            )
        )
    if cancellation.cancelled:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.CANCELLED,
                "Magnetic-lasso edge extraction was cancelled.",
            )
        )
    # Premultiplication ignores invisible RGB noise; alpha still contributes
    # a real boundary, including opaque black against transparent black.
    normalized = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    raw = np.frombuffer(
        normalized.constBits(),
        dtype=np.uint8,
        count=int(normalized.sizeInBytes()),
    ).reshape(height, int(normalized.bytesPerLine()))
    rgba = raw[:, : width * 4].reshape(height, width, 4)
    edges = np.empty((height, width), dtype=np.uint8)
    tile_rows = min(128, working_rows - 2)
    for y0 in range(0, height, tile_rows):
        if cancellation.cancelled:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.CANCELLED,
                    "Magnetic-lasso edge extraction was cancelled.",
                )
            )
        y1 = min(height, y0 + tile_rows)
        halo_start, halo_end = max(0, y0 - 1), min(height, y1 + 1)
        tile = rgba[halo_start:halo_end]
        strength = np.zeros((y1 - y0, width), dtype=np.float32)
        channel_count = 3 if np.all(tile[:, :, 3] == 255) else 4
        for channel_index in range(channel_count):
            if channel_index and np.array_equal(
                tile[:, :, channel_index], tile[:, :, 0]
            ):
                continue
            channel = tile[:, :, channel_index].astype(np.float32)
            gx, gy = np.zeros_like(channel), np.zeros_like(channel)
            if width > 1:
                gx[:, 1:-1] = (channel[:, 2:] - channel[:, :-2]) * 0.5
                gx[:, 0] = channel[:, 1] - channel[:, 0]
                gx[:, -1] = channel[:, -1] - channel[:, -2]
            if len(channel) > 1:
                gy[1:-1] = (channel[2:] - channel[:-2]) * 0.5
                gy[0] = channel[1] - channel[0]
                gy[-1] = channel[-1] - channel[-2]
            # Taking one square root after the channel maximum is equivalent
            # to computing each magnitude, with substantially less work.
            np.square(gx, out=gx)
            np.square(gy, out=gy)
            gx += gy
            np.maximum(strength, gx[y0 - halo_start : y1 - halo_start], out=strength)
        # Absolute channel contrast keeps noise from being promoted to a strong
        # edge just because the rest of the image has little contrast.
        np.sqrt(strength, out=strength)
        strength *= 2.0
        np.clip(strength, 0.0, 255.0, out=strength)
        edges[y0:y1] = strength
    return edges


def _snap_to_edge(
    edge_strength: np.ndarray,
    cursor: QPointF,
    options: MagneticLassoOptions,
) -> QPointF:
    height, width = edge_strength.shape
    cx = int(round(cursor.x()))
    cy = int(round(cursor.y()))
    radius = max(1, int(options.width))
    x0 = max(0, cx - radius)
    x1 = min(width - 1, cx + radius)
    y0 = max(0, cy - radius)
    y1 = min(height - 1, cy + radius)
    crop = edge_strength[y0 : y1 + 1, x0 : x1 + 1].astype(np.float32) / 255.0
    if crop.size == 0:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.EDGE_NOT_FOUND,
                "Magnetic-lasso detection region is empty.",
            )
        )
    yy, xx = np.ogrid[y0 : y1 + 1, x0 : x1 + 1]
    distance = np.hypot(xx - cx, yy - cy)
    inside = distance <= radius
    threshold = float(options.contrast) / 100.0
    eligible = inside & (crop >= threshold)
    if not bool(np.any(eligible)):
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.EDGE_NOT_FOUND,
                "No eligible edge was found inside the detection width.",
            )
        )
    score = crop - (distance / max(1.0, float(radius))) * 0.22
    score = np.where(eligible, score, -np.inf)
    local_y, local_x = np.unravel_index(int(np.argmax(score)), score.shape)
    return QPointF(float(x0 + local_x), float(y0 + local_y))


def _least_cost_path(
    edge_strength: np.ndarray,
    start: QPointF,
    target: QPointF,
    options: MagneticLassoOptions,
    *,
    budget: MagneticLassoBudget,
    cancellation: MagneticLassoCancellation | None,
) -> list[QPointF]:
    height, width = edge_strength.shape
    sx = max(0, min(width - 1, int(round(start.x()))))
    sy = max(0, min(height - 1, int(round(start.y()))))
    tx = max(0, min(width - 1, int(round(target.x()))))
    ty = max(0, min(height - 1, int(round(target.y()))))
    if (sx, sy) == (tx, ty):
        return [QPointF(float(sx), float(sy))]

    margin = max(2, int(options.width))
    x0 = max(0, min(sx, tx) - margin)
    x1 = min(width - 1, max(sx, tx) + margin)
    y0 = max(0, min(sy, ty) - margin)
    y1 = min(height - 1, max(sy, ty) + margin)
    region_width = x1 - x0 + 1
    region_height = y1 - y0 + 1
    search_pixels = region_width * region_height
    if search_pixels > budget.max_search_pixels:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.SEARCH_BUDGET_EXCEEDED,
                "Magnetic-lasso search region exceeds the pixel budget.",
            )
        )
    estimated_bytes = int(edge_strength.nbytes) + search_pixels * 48
    if estimated_bytes > budget.max_memory_bytes:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.MEMORY_BUDGET_EXCEEDED,
                "Magnetic-lasso search exceeds the memory budget.",
            )
        )

    lsx, lsy = sx - x0, sy - y0
    ltx, lty = tx - x0, ty - y0
    costs = np.full((region_height, region_width), np.inf, dtype=np.float32)
    parents = np.full((region_height, region_width), -1, dtype=np.int8)
    closed = np.zeros((region_height, region_width), dtype=np.bool_)
    costs[lsy, lsx] = 0.0
    directions = (
        (1, 0, 1.0),
        (-1, 0, 1.0),
        (0, 1, 1.0),
        (0, -1, 1.0),
        (1, 1, math.sqrt(2.0)),
        (1, -1, math.sqrt(2.0)),
        (-1, 1, math.sqrt(2.0)),
        (-1, -1, math.sqrt(2.0)),
    )
    edge_crop = edge_strength[y0 : y1 + 1, x0 : x1 + 1]
    contrast_power = 1.0 + (float(options.contrast) / 35.0)
    pixel_costs = (
        0.08 + (1.0 - edge_crop.astype(np.float32) / 255.0) ** contrast_power * 4.0
    )
    queue: list[tuple[float, float, int, int]] = [
        (_heuristic(lsx, lsy, ltx, lty), 0.0, lsx, lsy)
    ]
    reached = False
    started = perf_counter()
    expanded_nodes = 0
    while queue:
        if cancellation is not None and cancellation.cancelled:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.CANCELLED,
                    "Magnetic-lasso search was cancelled.",
                )
            )
        if (perf_counter() - started) * 1000.0 > budget.max_search_ms:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.TIME_BUDGET_EXCEEDED,
                    "Magnetic-lasso search exceeded the time budget.",
                )
            )
        _priority, current_cost, x, y = heapq.heappop(queue)
        if closed[y, x]:
            continue
        closed[y, x] = True
        expanded_nodes += 1
        if expanded_nodes > budget.max_expanded_nodes:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.SEARCH_BUDGET_EXCEEDED,
                    "Magnetic-lasso search exceeded the node budget.",
                )
            )
        if (x, y) == (ltx, lty):
            reached = True
            break
        for direction_index, (dx, dy, step) in enumerate(directions):
            nx, ny = x + dx, y + dy
            if not (0 <= nx < region_width and 0 <= ny < region_height):
                continue
            if closed[ny, nx]:
                continue
            pixel_cost = float(pixel_costs[ny, nx])
            candidate = current_cost + (step * pixel_cost)
            if candidate >= float(costs[ny, nx]):
                continue
            costs[ny, nx] = candidate
            parents[ny, nx] = direction_index
            priority = candidate + _heuristic(nx, ny, ltx, lty)
            heapq.heappush(queue, (priority, candidate, nx, ny))

    if not reached:
        raise MagneticLassoPathUnavailable(
            MagneticLassoUnavailable(
                MagneticLassoUnavailableCode.NO_PATH,
                "No magnetic path reaches the requested edge.",
            )
        )
    local_path: list[tuple[int, int]] = [(ltx, lty)]
    x, y = ltx, lty
    while (x, y) != (lsx, lsy):
        direction_index = int(parents[y, x])
        if direction_index < 0:
            raise MagneticLassoPathUnavailable(
                MagneticLassoUnavailable(
                    MagneticLassoUnavailableCode.NO_PATH,
                    "Magnetic path reconstruction is incomplete.",
                )
            )
        dx, dy, _step = directions[direction_index]
        x -= dx
        y -= dy
        local_path.append((x, y))
    local_path.reverse()
    return [QPointF(float(x0 + x), float(y0 + y)) for x, y in local_path]


def _heuristic(x: int, y: int, tx: int, ty: int) -> float:
    return math.hypot(tx - x, ty - y) * 0.08


def _clamp_point(point: QPointF, width: int, height: int) -> QPointF:
    return QPointF(
        float(max(0, min(width - 1, int(round(point.x()))))),
        float(max(0, min(height - 1, int(round(point.y()))))),
    )


def _distance(first: QPointF, second: QPointF) -> float:
    return math.hypot(second.x() - first.x(), second.y() - first.y())


def _extend_without_duplicate(target: list[QPointF], source: list[QPointF]) -> None:
    for point in source:
        if target and _distance(target[-1], point) == 0.0:
            continue
        target.append(QPointF(point))


__all__ = [
    "MagneticLassoBudget",
    "MagneticLassoCancellation",
    "MagneticLassoOptions",
    "MagneticLassoPathUnavailable",
    "MagneticLassoSession",
    "MagneticLassoUnavailable",
    "MagneticLassoUnavailableCode",
    "options_for_controller",
    "report_magnetic_lasso_status",
    "report_source_required",
]
