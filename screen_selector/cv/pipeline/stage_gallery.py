from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Callable, Iterable, Optional

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QImage,
    QPainter,
    QPalette,
    QPixmap,
    QResizeEvent,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QDialog,
)

from ui_common.assets import load_icon
from ui_common.palette import make_secondary

from .registry import get_step_title
from .ui.step_previews import StepPreviewsPanel
from .ui.step_result_model import StepResult, collect_step_results


logger = logging.getLogger(__name__)

LINEAR_SOURCE = "linear"
GRAPH_SOURCE = "graph"
_GALLERY_WINDOW_ATTR = "_pipeline_stage_gallery_window"
_HOVER_OPEN_DELAY_MS = 650
_HOVER_CLOSE_DELAY_MS = 360
_HOVER_PANE_MARGIN = 14


@dataclass(frozen=True, slots=True)
class StageGalleryItem:
    index: int
    stage_id: str
    stage_type: str
    title: str
    image: QImage | None
    meta: str
    details: str
    status: str
    result: StepResult | None = None


@dataclass(frozen=True, slots=True)
class StageGallerySnapshot:
    source: str
    items: tuple[StageGalleryItem, ...]
    message: str = ""


def _is_valid_image(value: Any) -> bool:
    return isinstance(value, QImage) and not value.isNull()


def result_preview(result: StepResult) -> QImage | None:
    # The runtime's combined preview includes all geometry and its original ROI
    # mapping. Inputs remain selectable materials, never an output substitute.
    for direction in ("preview", "output"):
        for material in result.materials:
            if material.direction == direction and material.available and material.image is not None:
                return QImage(material.image)
    return None


def _runtime_source(panel: Any, trace: Iterable[dict[str, Any]]) -> str:
    frame = getattr(panel, "_pipeline_frame", None)
    metrics = dict(getattr(frame, "metrics", {}) or {})
    if str(metrics.get("runtime") or "").strip() == "advanced_method_flow":
        return GRAPH_SOURCE
    if any(str(entry.get("trace_role") or "").strip() for entry in trace):
        return GRAPH_SOURCE
    return LINEAR_SOURCE


def _cv_mode_for_panel(panel: Any) -> str:
    from ..app_mode import parse_app_mode

    editor = getattr(panel, "pipeline_editor", None)
    getter = getattr(editor, "get_spec", None)
    if callable(getter):
        try:
            return parse_app_mode(getattr(getter(), "cv_mode", "general") or "general").value
        except Exception as exc:
            logger.debug("Stage gallery: failed to resolve CV mode", exc_info=exc)
    return "general"


def _format_issue(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("message") or value.get("code") or value)
    return str(value)


def _preview_projection(entry: dict[str, Any]) -> dict[str, Any]:
    candidates = [(entry, "qimg")]
    candidates.extend(
        (payload, "preview_qimg")
        for collection in ("output_payloads",)
        for payload in entry.get(collection) or ()
        if isinstance(payload, dict)
    )
    for payload, image_key in candidates:
        if _is_valid_image(payload.get(image_key)):
            return dict(dict(payload.get("debug") or {}).get("preview_projection") or {})
    for payload, _ in candidates:
        projection = dict(dict(payload.get("debug") or {}).get("preview_projection") or {})
        if projection:
            return projection
    return {}


def _item_details(entry: dict[str, Any], image: QImage | None) -> tuple[str, str, str]:
    lines: list[str] = []
    meta: list[str] = []
    status = str(entry.get("runtime_state") or entry.get("status") or "").strip()
    family = str(entry.get("family") or entry.get("trace_role") or "").strip()
    io_signature = str(entry.get("io") or "").strip()
    runtime_summary = str(entry.get("runtime_summary") or "").strip()
    ms = entry.get("ms")
    mask_cov = entry.get("mask_cov")

    if family:
        meta.append(family)
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Семейство / роль: {value}").format(value=family))
    if io_signature:
        meta.append(io_signature)
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Входы и выходы: {value}").format(value=io_signature))
    if ms is not None:
        meta.append(f"{ms} ms")
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Время выполнения: {value} ms").format(value=ms))
    if mask_cov is not None:
        try:
            coverage = float(mask_cov) * 100.0
            meta.append(f"mask {coverage:.1f}%")
            lines.append(QCoreApplication.translate('PipelineStageGallery', "Покрытие маски: {value:.1f}%").format(value=coverage))
        except (TypeError, ValueError):
            logger.debug("Stage gallery: invalid mask coverage value=%r", mask_cov)
    if status:
        meta.append(status)
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Состояние: {value}").format(value=status))
    projection = _preview_projection(entry)
    if projection:
        if projection.get("kind") == "omitted_budget":
            meta.append(QCoreApplication.translate('PipelineStageGallery', "Без миниатюры"))
            lines.append(QCoreApplication.translate('PipelineStageGallery', "Миниатюра не сохранена: достигнут лимит памяти истории. Данные результата не изменены."))
        else:
            meta.append(QCoreApplication.translate('PipelineStageGallery', "Миниатюра"))
            original = projection.get("source_size", ())
            if len(original) == 2:
                lines.append(QCoreApplication.translate('PipelineStageGallery', "Исходное изображение: {width} × {height}. История содержит уменьшенный предпросмотр.").format(width=original[0], height=original[1]))
    if image is not None:
        dimensions = f"{image.width()} x {image.height()}"
        meta.append(dimensions)
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Размер изображения: {value}").format(value=dimensions))
    elif not projection:
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Этот этап не опубликовал визуальный результат."))
    if runtime_summary:
        lines.extend(("", runtime_summary))

    warnings = [
        _format_issue(item)
        for key in ("warnings", "compat_warnings", "issues")
        for item in (entry.get(key) or ())
        if _format_issue(item).strip()
    ]
    if warnings:
        lines.append("")
        lines.append(QCoreApplication.translate('PipelineStageGallery', "Диагностика:"))
        lines.extend(f"- {item}" for item in warnings)

    return "  •  ".join(meta), "\n".join(lines), status


def collect_stage_gallery_snapshot(
    panel: Any,
    *,
    expected_source: str,
) -> StageGallerySnapshot:
    """Build an immutable UI snapshot from the existing panel-owned execution trace."""

    normalized_expected = str(expected_source or LINEAR_SOURCE).strip().lower()
    if normalized_expected not in {LINEAR_SOURCE, GRAPH_SOURCE}:
        raise ValueError(f"Unknown stage gallery source: {expected_source!r}")

    raw_trace = getattr(panel, "_pipeline_step_previews", None)
    from ..frame_trials.runtime import active_trials
    trials = active_trials(panel)
    if trials is not None:
        result = trials.selected_result
        raw_trace = result.pipeline_trace if result is not None else ()
    trace = [dict(entry) for entry in (raw_trace or ()) if isinstance(entry, dict)]
    if not trace:
        return StageGallerySnapshot(
            source=normalized_expected,
            items=(),
            message=QCoreApplication.translate('PipelineStageGallery', "Нет результатов. Сначала запустите этот pipeline."),
        )

    actual_source = _runtime_source(panel, trace)
    if trials is not None:
        actual_source = GRAPH_SOURCE if result.ui_mode == "pipeline_graph" else LINEAR_SOURCE
    if actual_source != normalized_expected:
        other = QCoreApplication.translate('PipelineStageGallery', "графа") if actual_source == GRAPH_SOURCE else QCoreApplication.translate('PipelineStageGallery', "цепочки обработки")
        return StageGallerySnapshot(
            source=normalized_expected,
            items=(),
            message=QCoreApplication.translate('PipelineStageGallery',
                "Последний runtime относится к {source}. Запустите текущий интерфейс и обновите галерею."
            ).format(source=other),
        )

    cv_mode = _cv_mode_for_panel(panel)
    items: list[StageGalleryItem] = []
    for fallback_index, (entry, result) in enumerate(zip(trace, collect_step_results(trace)), start=1):
        image = result_preview(result)
        stage_type = str(entry.get("type") or "").strip()
        title = str(entry.get("title") or "").strip()
        if (not title or title == stage_type) and stage_type:
            try:
                title = str(get_step_title(stage_type, cv_mode=cv_mode) or stage_type)
            except Exception as exc:
                logger.debug(
                    "Stage gallery: failed to resolve title for step_type=%s",
                    stage_type,
                    exc_info=exc,
                )
                title = stage_type
        if not title:
            title = QCoreApplication.translate('PipelineStageGallery', "Этап {index}").format(index=fallback_index)
        try:
            index = int(entry.get("idx") or fallback_index)
        except (TypeError, ValueError):
            index = fallback_index
        meta, details, status = _item_details(entry, image)
        items.append(
            StageGalleryItem(
                index=index,
                stage_id=str(entry.get("id") or f"stage-{fallback_index}"),
                stage_type=stage_type,
                title=title,
                image=image,
                meta=meta,
                details=details,
                status=status,
                result=result,
            )
        )

    image_count = sum(1 for item in items if item.image is not None)
    return StageGallerySnapshot(
        source=normalized_expected,
        items=tuple(items),
        message=QCoreApplication.translate('PipelineStageGallery', "{count} этапов, {images} с изображением").format(
            count=len(items),
            images=image_count,
        ),
    )


class StageImageView(QGraphicsView):
    """Large inspection viewport with fit, actual size, wheel zoom and panning."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item: QGraphicsPixmapItem | None = None
        self._fit_mode = True
        self._zoom_steps = 0
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumSize(460, 420)
        self._apply_palette()
        self.set_empty(QCoreApplication.translate('PipelineStageGallery', "Наведите курсор на карточку этапа"))

    def _apply_palette(self) -> None:
        self.setBackgroundBrush(self.palette().color(QPalette.ColorRole.Base))

    def changeEvent(self, event) -> None:
        if event.type() in {
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
        }:
            self._apply_palette()
        super().changeEvent(event)

    def set_empty(self, message: str) -> None:
        self._scene.clear()
        self._pixmap_item = None
        text = self._scene.addText(str(message or ""))
        text.setDefaultTextColor(self.palette().color(QPalette.ColorRole.PlaceholderText))
        bounds = text.boundingRect()
        text.setPos(-bounds.width() / 2.0, -bounds.height() / 2.0)
        self._scene.setSceneRect(bounds.adjusted(-80, -80, 80, 80))
        self.resetTransform()
        self._fit_mode = True
        self._zoom_steps = 0

    def set_image(self, image: QImage | None) -> None:
        if image is None or image.isNull():
            self.set_empty(QCoreApplication.translate('PipelineStageGallery', "Визуальный результат для этого этапа отсутствует"))
            return
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            self.set_empty(QCoreApplication.translate('PipelineStageGallery', "Не удалось подготовить изображение для просмотра"))
            return
        self._scene.clear()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._scene.setSceneRect(self._pixmap_item.boundingRect())
        self.fit_image()

    def fit_image(self) -> None:
        if self._pixmap_item is None:
            return
        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._fit_mode = True
        self._zoom_steps = 0

    def actual_size(self) -> None:
        if self._pixmap_item is None:
            return
        self.resetTransform()
        self.centerOn(self._pixmap_item)
        self._fit_mode = False
        self._zoom_steps = 0

    def zoom_by(self, factor: float) -> None:
        if self._pixmap_item is None or factor <= 0:
            return
        next_steps = self._zoom_steps + (1 if factor > 1.0 else -1)
        if not -12 <= next_steps <= 24:
            return
        self.scale(factor, factor)
        self._fit_mode = False
        self._zoom_steps = next_steps

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item is None:
            super().wheelEvent(event)
            return
        self.zoom_by(1.18 if event.angleDelta().y() > 0 else 1.0 / 1.18)
        event.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._fit_mode:
            self.fit_image()


class StageHoverPreview(QFrame):
    """Delayed in-dialog preview for an existing pipeline card or graph node."""

    entered = Signal()
    left = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("stageGalleryHoverPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(600, 500)
        self.setStyleSheet(
            """
            QFrame#stageGalleryHoverPreview {
                background: palette(window);
                border: 1px solid palette(highlight);
                border-radius: 12px;
            }
            QLabel#stageGalleryHoverTitle {
                color: palette(window-text);
                font-weight: 700;
                font-size: 14px;
            }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.title_label = QLabel(self)
        self.title_label.setObjectName("stageGalleryHoverTitle")
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.title_label, 1)
        layout.addLayout(header)

        self.meta_label = QLabel(self)
        self.meta_label.setObjectName("stageGalleryHoverMeta")
        make_secondary(self.meta_label)
        self.meta_label.setWordWrap(True)
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.meta_label.hide()
        self.result_inspector = StepPreviewsPanel(self)
        # Keep the inspector's translation context and material viewer intact.
        # The popup header already identifies its single hovered stage.
        inspector = self.result_inspector
        for widget in (inspector.title, inspector.run_label,
                       inspector.previous_button, inspector.stage_box,
                       inspector.next_button):
            widget.hide()
        self.image_view = self.result_inspector.image_view
        self.fit_button = self.result_inspector.fit_button
        self.actual_size_button = self.result_inspector.actual_size_button
        layout.addWidget(self.result_inspector, 1)
        self.details_label = QLabel(self)
        self.details_label.setObjectName("stageGalleryHoverDetails")
        make_secondary(self.details_label)
        self.details_label.setWordWrap(True)
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setMaximumHeight(96)
        self.details_label.hide()

        self._geometry_animation = QPropertyAnimation(self, b"geometry", self)
        self._geometry_animation.setDuration(130)
        self._geometry_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _set_stage_result(self, result: StepResult) -> None:
        inspector = self.result_inspector
        previous_stage = inspector.selected_stage_id
        previous_material = inspector.material_box.currentData()
        # The frozen projection is already the standard inspector's model;
        # don't reconstruct payloads or reinterpret geometry/coordinates here.
        inspector._requested_stage_id = None
        inspector.stages = (result,)
        inspector._stale = False
        inspector._rebuild_choices()
        if previous_stage != result.stage_id or previous_material is None:
            from .ui.contour_measurements import contour_measurements
            measured = next((material.identity for material in result.materials
                if material.direction == "output" and material.available and material.image is not None
                and contour_measurements(material.table) is not None), None)
            preview_index = inspector._find_data(inspector.material_box, measured or ("preview", ""))
            inspector.material_box.setCurrentIndex(max(0, preview_index))

    def show_item(self, item: StageGalleryItem, target: QRect, origin: QRect) -> None:
        self.title_label.setText(f"{item.index}. {item.title}")
        self.meta_label.setText(item.meta)
        self.details_label.setText(item.details)
        self.details_label.hide()
        result = item.result
        if result is None:
            result = collect_step_results([{
                "id": item.stage_id, "title": item.title, "type": item.stage_type,
                "status": item.status, "qimg": item.image,
                "runtime_summary": item.details,
            }])[0]
        self._set_stage_result(result)
        self.result_inspector.set_supplementary_details(item.details)
        self._geometry_animation.stop()
        # Animate within the readable target; Qt's popup minimum must not expand
        # a tiny origin rectangle across the persistent sidebar.
        inset_x = min(10, max(0, (target.width() - self.minimumWidth()) // 2))
        inset_y = min(10, max(0, (target.height() - self.minimumHeight()) // 2))
        start = target.adjusted(inset_x, inset_y, -inset_x, -inset_y)
        self.setGeometry(start)
        self.show()
        self.raise_()
        self._geometry_animation.setStartValue(start)
        self._geometry_animation.setEndValue(target)
        self._geometry_animation.start()

    def enterEvent(self, event) -> None:
        self.entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.left.emit()
        super().leaveEvent(event)


class PipelineStageGalleryDialog(QDialog):
    """Modeless full-size host for the existing pipeline editor and delayed previews."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("CVExpandedWorkflowWindow")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setWindowFlag(Qt.WindowType.WindowSystemMenuHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setMinimumSize(980, 680)
        self._initial_geometry_applied = False
        self._snapshot_provider: Callable[[], StageGallerySnapshot] | None = None
        self._source = LINEAR_SOURCE
        self._items: tuple[StageGalleryItem, ...] = ()
        self._connected_panel_id: int | None = None
        self._attached_editor: QWidget | None = None
        self._attached_editor_parent: QWidget | None = None
        self._attached_editor_layout: Any | None = None
        self._attached_editor_index = -1
        self._hover_targets: dict[QWidget, int] = {}
        self._graph_hover_view: Any | None = None
        self._pending_hover_index: int | None = None
        self._pending_hover_origin = QRect()
        self._pinned_hover_index: int | None = None
        self._visible_hover_index: int | None = None
        self._panel_toggle_buttons: list[QToolButton] = []

        self._hover_open_timer = QTimer(self)
        self._hover_open_timer.setSingleShot(True)
        self._hover_open_timer.setInterval(_HOVER_OPEN_DELAY_MS)
        self._hover_open_timer.timeout.connect(self._show_pending_hover)
        self._hover_hide_timer = QTimer(self)
        self._hover_hide_timer.setSingleShot(True)
        self._hover_hide_timer.setInterval(_HOVER_CLOSE_DELAY_MS)
        self._hover_hide_timer.timeout.connect(self._hide_hover_preview)

        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        self.sidebar = QFrame(self)
        self.sidebar.setObjectName("CVExpandedWorkflowSidebar")
        self.sidebar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Expanding)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(6, 6, 6, 6)
        sidebar_layout.setSpacing(8)
        root.addWidget(self.sidebar, 0)
        toolbar = QVBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)
        self._toolbar_layout = toolbar
        self.source_label = QLabel(self.sidebar)
        self.source_label.setWordWrap(True)
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        source_font = self.source_label.font()
        source_font.setBold(True)
        self.source_label.setFont(source_font)
        sidebar_layout.addWidget(self.source_label)
        self.status_label = QLabel(self.sidebar)
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.status_label)
        sidebar_layout.addWidget(self.status_label)
        self.refresh_button = QPushButton(self.sidebar)
        self.refresh_button.setObjectName("CVExpandedWorkflowRefresh")
        self.refresh_button.setIcon(
            load_icon("action_refresh.svg", QStyle.StandardPixmap.SP_BrowserReload)
        )
        toolbar.addWidget(self.refresh_button)
        self.close_button = QPushButton(self.sidebar)
        self.close_button.setObjectName("CVExpandedWorkflowClose")
        toolbar.addWidget(self.close_button)
        sidebar_layout.addLayout(toolbar)

        self.hint_label = QLabel(self.sidebar)
        self.hint_label.setWordWrap(True)
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        make_secondary(self.hint_label)
        sidebar_layout.addWidget(self.hint_label)
        sidebar_layout.addStretch(1)
        for label in (self.source_label, self.status_label, self.hint_label):
            # Keep word-wrap sizing; Maximum would cap a narrow label at the
            # height of its wider sizeHint. The bottom stretch takes spare room.
            policy = label.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
            policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            label.setSizePolicy(policy)

        self.editor_pane = QFrame(self)
        self.editor_pane.setObjectName("stageGalleryEditorPane")
        self.editor_pane.setStyleSheet(
            "QFrame#stageGalleryEditorPane { background: palette(window); "
            "border: 1px solid palette(mid); border-radius: 8px; }"
        )
        self.editor_layout = QVBoxLayout(self.editor_pane)
        self.editor_layout.setContentsMargins(6, 6, 6, 6)
        self.editor_layout.setSpacing(0)
        self.editor_placeholder = QLabel(self.editor_pane)
        self.editor_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor_placeholder.setWordWrap(True)
        make_secondary(self.editor_placeholder)
        self.editor_layout.addWidget(self.editor_placeholder, 1)
        root.addWidget(self.editor_pane, 1)

        self._hover_popup = StageHoverPreview(self)
        # Even at the smallest window size, keep the readable result inside the
        # editor area rather than allowing its Qt minimum to cover the sidebar.
        self.editor_pane.setMinimumWidth(self._hover_popup.minimumWidth() + 2 * _HOVER_PANE_MARGIN)
        self.editor_pane.setMinimumHeight(self._hover_popup.minimumHeight() + 2 * _HOVER_PANE_MARGIN)
        self._hover_popup.entered.connect(self._cancel_hover_hide)
        self._hover_popup.left.connect(self._schedule_hover_hide)
        self._hover_popup.hide()
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button.clicked.connect(self.close)
        self.retranslate_ui()

    def set_context(
        self,
        *,
        panel: Any,
        source: str,
        provider: Callable[[], StageGallerySnapshot],
        editor_widget: QWidget | None = None,
    ) -> None:
        normalized_source = str(source or LINEAR_SOURCE).strip().lower()
        if normalized_source not in {LINEAR_SOURCE, GRAPH_SOURCE}:
            raise ValueError(f"Unknown stage gallery source: {source!r}")
        self._source = normalized_source
        self._snapshot_provider = provider
        self._pinned_hover_index = None
        self._attach_editor(editor_widget)
        self.retranslate_ui()

        panel_id = id(panel)
        if panel_id == self._connected_panel_id:
            return
        signal = getattr(panel, "result_ready", None)
        connect = getattr(signal, "connect", None)
        if callable(connect):
            try:
                connect(self._on_result_ready)
                self._connected_panel_id = panel_id
            except Exception as exc:
                logger.debug("Stage gallery: failed to connect result_ready", exc_info=exc)

    def retranslate_ui(self) -> None:
        if self._source == GRAPH_SOURCE:
            self.setWindowTitle(QCoreApplication.translate('PipelineStageGallery', "Шаги графа обработки"))
            self.source_label.setText(QCoreApplication.translate('PipelineStageGallery', "Граф обработки"))
        else:
            self.setWindowTitle(QCoreApplication.translate('PipelineStageGallery', "Шаги цепочки"))
            self.source_label.setText(QCoreApplication.translate('PipelineStageGallery', "Цепочка"))
        self.refresh_button.setText(QCoreApplication.translate('PipelineStageGallery', "Обновить"))
        self.close_button.setText(QCoreApplication.translate('PipelineStageGallery', "Закрыть"))
        self.refresh_button.setToolTip(QCoreApplication.translate('PipelineStageGallery', "Перечитать последнюю трассу выполнения"))
        self.hint_label.setText(
            QCoreApplication.translate('PipelineStageGallery',
                "Наведите курсор на карточку или узел и задержите его, чтобы открыть большой результат. "
                "Клик закрепляет просмотр; Esc освобождает его. Наведение не меняет выбранный этап."
            )
        )
        self.editor_placeholder.setText(QCoreApplication.translate('PipelineStageGallery', "Редактор pipeline недоступен"))
        self.refresh_button.setAccessibleName(self.refresh_button.text())
        self.close_button.setAccessibleName(self.close_button.text())
        self._sync_sidebar_width()

    def _sync_sidebar_width(self) -> None:
        """Keep controls compact while respecting translated text and font metrics."""
        layout = self.sidebar.layout()
        layout.invalidate()
        margins = layout.contentsMargins()
        preferred = self.sidebar.fontMetrics().averageCharWidth() * 28
        required = max((control.minimumSizeHint().width()
                        for control in (self.refresh_button, self.close_button, *self._panel_toggle_buttons)), default=0)
        self.sidebar.setMaximumWidth(max(preferred, required) + margins.left() + margins.right())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if not hasattr(self, "sidebar"):
            return
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() in {QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange}:
            self._sync_sidebar_width()

    def _attach_editor(self, editor_widget: QWidget | None) -> None:
        if editor_widget is self._attached_editor:
            self.editor_placeholder.setVisible(editor_widget is None)
            self._set_panel_toggle_actions(editor_widget)
            self._bind_hover_targets()
            return
        self._restore_editor()
        if editor_widget is None:
            self.editor_placeholder.setVisible(True)
            return

        original_parent = editor_widget.parentWidget()
        original_layout = original_parent.layout() if original_parent is not None else None
        if original_parent is None or original_layout is None:
            logger.warning("Stage gallery: cannot detach editor without a parent layout")
            self.editor_placeholder.setVisible(True)
            return

        self._attached_editor = editor_widget
        self._attached_editor_parent = original_parent
        self._attached_editor_layout = original_layout
        self._attached_editor_index = original_layout.indexOf(editor_widget)
        original_layout.removeWidget(editor_widget)
        editor_widget.setParent(self.editor_pane)
        self.editor_layout.addWidget(editor_widget, 1)
        self.editor_placeholder.setVisible(False)
        self._set_editor_runtime_previews(editor_widget, True)
        set_panel_header_visible = getattr(editor_widget, "set_panel_header_visible", None)
        if callable(set_panel_header_visible):
            set_panel_header_visible(False)
        self._set_panel_toggle_actions(editor_widget)
        editor_widget.show()
        QTimer.singleShot(0, self._bind_hover_targets)

    def _set_panel_toggle_actions(self, editor_widget: QWidget | None) -> None:
        for button in self._panel_toggle_buttons:
            self._toolbar_layout.removeWidget(button)
            button.deleteLater()
        self._panel_toggle_buttons.clear()

        action_provider = getattr(editor_widget, "panel_toggle_actions", None)
        actions = tuple(action_provider()) if callable(action_provider) else ()
        insert_at = self._toolbar_layout.indexOf(self.refresh_button)
        for action in actions:
            button = QToolButton(self.sidebar)
            button.setObjectName(f"CVExpandedWorkflowPanelToggle{len(self._panel_toggle_buttons)}")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setAutoRaise(True)
            button.setDefaultAction(action)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setAccessibleName(action.text())
            self._toolbar_layout.insertWidget(insert_at, button)
            self._panel_toggle_buttons.append(button)
            insert_at += 1
        controls = [*self._panel_toggle_buttons, self.refresh_button, self.close_button]
        for first, second in zip(controls, controls[1:]):
            QWidget.setTabOrder(first, second)
        self._sync_sidebar_width()

    def _restore_editor(self) -> None:
        editor_widget = self._attached_editor
        if editor_widget is None:
            self._clear_hover_targets()
            return
        self._clear_hover_targets()
        self._set_editor_runtime_previews(editor_widget, False)
        set_panel_header_visible = getattr(editor_widget, "set_panel_header_visible", None)
        if callable(set_panel_header_visible):
            set_panel_header_visible(True)
        self._set_panel_toggle_actions(None)
        self.editor_layout.removeWidget(editor_widget)
        parent = self._attached_editor_parent
        layout = self._attached_editor_layout
        index = self._attached_editor_index
        if parent is not None and layout is not None:
            editor_widget.setParent(parent)
            if index >= 0:
                layout.insertWidget(index, editor_widget)
            else:
                layout.addWidget(editor_widget)
        else:
            logger.warning("Stage gallery: original editor parent disappeared before restore")
            editor_widget.setParent(None)
        self._attached_editor = None
        self._attached_editor_parent = None
        self._attached_editor_layout = None
        self._attached_editor_index = -1
        self.editor_placeholder.setVisible(True)

    @staticmethod
    def _set_editor_runtime_previews(editor_widget: QWidget, visible: bool) -> None:
        graph_view = getattr(editor_widget, "graph_view", None)
        set_graph_previews = getattr(graph_view, "set_node_preview_visibility", None)
        if callable(set_graph_previews):
            set_graph_previews(bool(visible))
            return
        set_linear_previews = getattr(editor_widget, "set_inline_stage_preview_visibility", None)
        if callable(set_linear_previews):
            set_linear_previews(bool(visible))
            duplicate_preview_pane = getattr(editor_widget, "pipeline_previews_pane", None)
            if isinstance(duplicate_preview_pane, QWidget):
                duplicate_preview_pane.setVisible(not bool(visible))

    def closeEvent(self, event: QCloseEvent) -> None:
        self._hide_hover_preview()
        self._restore_editor()
        super().closeEvent(event)

    def refresh(self) -> None:
        provider = self._snapshot_provider
        if provider is None:
            self._replace_items(
                StageGallerySnapshot(
                    source=self._source,
                    items=(),
                    message=QCoreApplication.translate('PipelineStageGallery', "Источник трассы выполнения недоступен."),
                )
            )
            return
        try:
            snapshot = provider()
        except Exception as exc:
            logger.exception("Stage gallery: failed to build runtime snapshot")
            snapshot = StageGallerySnapshot(
                source=self._source,
                items=(),
                message=QCoreApplication.translate('PipelineStageGallery', "Не удалось открыть результаты: {error}").format(error=exc),
            )
        self._replace_items(snapshot)

    def _replace_items(self, snapshot: StageGallerySnapshot) -> None:
        self._items = tuple(snapshot.items)
        self.status_label.setText(snapshot.message)
        self._sync_sidebar_width()
        self._pinned_hover_index = None
        self._hide_hover_preview()
        QTimer.singleShot(0, self._bind_hover_targets)

    def _item_index_by_stage_id(self, stage_id: str) -> int | None:
        return next(
            (
                index
                for index, item in enumerate(self._items)
                if item.stage_id == str(stage_id or "")
            ),
            None,
        )

    def _clear_hover_targets(self) -> None:
        for target in tuple(self._hover_targets):
            try:
                target.removeEventFilter(self)
            except RuntimeError:
                pass
        self._hover_targets.clear()
        view = self._graph_hover_view
        if view is not None:
            try:
                view.viewport().removeEventFilter(self)
            except RuntimeError:
                pass
        self._graph_hover_view = None

    def _bind_hover_targets(self) -> None:
        self._clear_hover_targets()
        editor = self._attached_editor
        if editor is None:
            return
        graph_view = getattr(editor, "graph_view", None)
        if graph_view is not None and hasattr(graph_view, "viewport"):
            viewport = graph_view.viewport()
            viewport.setMouseTracking(True)
            viewport.installEventFilter(self)
            self._graph_hover_view = graph_view
            return

        step_cards = dict(getattr(editor, "_step_cards", {}) or {})
        for stage_id, card in step_cards.items():
            item_index = self._item_index_by_stage_id(str(stage_id or ""))
            if item_index is None or not isinstance(card, QWidget):
                continue
            card.setMouseTracking(True)
            card.installEventFilter(self)
            self._hover_targets[card] = item_index

    def _origin_for_widget(self, widget: QWidget) -> QRect:
        top_left = widget.mapTo(self, QPoint(0, 0))
        return QRect(top_left, widget.size())

    def _schedule_hover_open(self, item_index: int, origin: QRect) -> None:
        if self._pinned_hover_index is not None:
            return
        if not 0 <= int(item_index) < len(self._items):
            return
        self._hover_hide_timer.stop()
        self._pending_hover_index = int(item_index)
        self._pending_hover_origin = QRect(origin)
        self._hover_open_timer.start()

    def _show_pending_hover(self) -> None:
        item_index = self._pending_hover_index
        if item_index is None:
            return
        self._show_hover_preview(item_index, self._pending_hover_origin)

    def _pin_hover(self, item_index: int, origin: QRect) -> None:
        if not 0 <= int(item_index) < len(self._items):
            return
        self._hover_open_timer.stop()
        self._pinned_hover_index = int(item_index)
        self._pending_hover_origin = QRect(origin)
        self._show_hover_preview(int(item_index), origin)

    def _schedule_hover_hide(self) -> None:
        self._hover_open_timer.stop()
        self._pending_hover_index = None
        if self._pinned_hover_index is None:
            self._hover_hide_timer.start()

    def _cancel_hover_hide(self) -> None:
        self._hover_hide_timer.stop()

    def _hide_hover_preview(self) -> None:
        self._hover_open_timer.stop()
        self._hover_hide_timer.stop()
        self._pending_hover_index = None
        self._visible_hover_index = None
        self._hover_popup.hide()

    def _show_hover_preview(self, item_index: int, origin: QRect) -> None:
        if not 0 <= int(item_index) < len(self._items):
            return
        item = self._items[int(item_index)]
        margin = _HOVER_PANE_MARGIN
        bounds = QRect(self.editor_pane.mapTo(self, QPoint()), self.editor_pane.size()).adjusted(
            margin, margin, -margin, -margin,
        )
        from .ui.contour_measurements import contour_measurements
        measured = item.result is not None and any(
            material.available and contour_measurements(material.table) is not None
            for material in item.result.materials)
        width = min(max(640, int(bounds.width() * (0.94 if measured else 0.58))), bounds.width())
        height = min(max(520, int(bounds.height() * (0.96 if measured else 0.76))), bounds.height())
        right_x = origin.right() + margin
        left_x = origin.left() - width - margin
        if right_x + width <= bounds.right():
            x = right_x
        elif left_x >= bounds.left():
            x = left_x
        else:
            x = bounds.left() + max(0, (bounds.width() - width) // 2)
        x = min(max(bounds.left(), x), bounds.right() - width + 1)
        y = min(max(bounds.top(), origin.top()), bounds.bottom() - height)
        self._visible_hover_index = int(item_index)
        self._hover_popup.show_item(item, QRect(x, y, width, height), origin)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # The horizontal layout settles after the window's resize event.
        QTimer.singleShot(0, self._reposition_hover_preview)

    def _reposition_hover_preview(self) -> None:
        if self._hover_popup.isVisible() and self._visible_hover_index is not None:
            self._show_hover_preview(self._visible_hover_index, self._pending_hover_origin)

    def _graph_item_index_at(self, point: QPoint) -> int | None:
        graph_view = self._graph_hover_view
        if graph_view is None:
            return None
        try:
            graphics_item = graph_view.itemAt(point)
        except Exception:
            return None
        while graphics_item is not None:
            node = getattr(graphics_item, "node", None)
            stage_id = str(getattr(node, "id", "") or "")
            if stage_id:
                return self._item_index_by_stage_id(stage_id)
            parent_item = getattr(graphics_item, "parentItem", None)
            graphics_item = parent_item() if callable(parent_item) else None
        return None

    def eventFilter(self, watched, event) -> bool:
        if watched in self._hover_targets:
            item_index = self._hover_targets[watched]
            origin = self._origin_for_widget(watched)
            if event.type() == QEvent.Type.Enter:
                self._schedule_hover_open(item_index, origin)
            elif event.type() == QEvent.Type.Leave:
                self._schedule_hover_hide()
            elif (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._pin_hover(item_index, origin)
        elif self._graph_hover_view is not None and watched is self._graph_hover_view.viewport():
            if event.type() == QEvent.Type.MouseMove:
                point = event.position().toPoint()
                item_index = self._graph_item_index_at(point)
                if item_index is None:
                    self._schedule_hover_hide()
                elif item_index != self._pending_hover_index:
                    global_point = watched.mapToGlobal(point)
                    local_point = self.mapFromGlobal(global_point)
                    self._schedule_hover_open(item_index, QRect(local_point, local_point))
            elif event.type() == QEvent.Type.Leave:
                self._schedule_hover_hide()
            elif (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
            ):
                point = event.position().toPoint()
                item_index = self._graph_item_index_at(point)
                if item_index is not None:
                    global_point = watched.mapToGlobal(point)
                    local_point = self.mapFromGlobal(global_point)
                    self._pin_hover(item_index, QRect(local_point, local_point))
        return super().eventFilter(watched, event)

    def _on_result_ready(self, *_args) -> None:
        if self.isVisible():
            QTimer.singleShot(0, self.refresh)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self._pinned_hover_index is not None:
            self._pinned_hover_index = None
            self._hide_hover_preview()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self._initial_geometry_applied:
            return
        self._initial_geometry_applied = True
        screen = self.screen()
        if screen is None:
            self.resize(1450, 880)
            return
        available = screen.availableGeometry()
        width = min(max(1180, int(available.width() * 0.9)), available.width())
        height = min(max(720, int(available.height() * 0.88)), available.height())
        self.resize(width, height)
        self.move(
            available.center().x() - width // 2,
            available.center().y() - height // 2,
        )


def show_stage_gallery(
    *,
    panel: Any,
    parent: Optional[QWidget],
    source: str,
) -> PipelineStageGalleryDialog:
    """Open or retarget the single optional stage gallery owned by a CV panel."""

    dialog = getattr(panel, _GALLERY_WINDOW_ATTR, None)
    if isinstance(dialog, PipelineStageGalleryDialog):
        try:
            dialog.windowTitle()
        except RuntimeError:
            dialog = None
    if dialog is None:
        # The editor itself may be the launcher. Keeping the dialog parentless avoids
        # a Qt ownership cycle when that editor is temporarily hosted in the window.
        dialog = PipelineStageGalleryDialog(None)
        setattr(panel, _GALLERY_WINDOW_ATTR, dialog)
        register_owned = getattr(panel, "register_owned_dialog", None)
        if callable(register_owned):
            register_owned(dialog)

    normalized_source = str(source or LINEAR_SOURCE).strip().lower()
    workspace = getattr(panel, "pipeline_editor", None)
    if normalized_source == GRAPH_SOURCE:
        editor_candidate = getattr(workspace, "graph_host", None)
    else:
        editor_candidate = getattr(workspace, "linear_editor", None)
    editor_widget = editor_candidate if isinstance(editor_candidate, QWidget) else None

    dialog.set_context(
        panel=panel,
        source=normalized_source,
        provider=lambda: collect_stage_gallery_snapshot(
            panel,
            expected_source=normalized_source,
        ),
        editor_widget=editor_widget,
    )
    dialog.refresh()
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


__all__ = [
    "GRAPH_SOURCE",
    "LINEAR_SOURCE",
    "PipelineStageGalleryDialog",
    "StageGalleryItem",
    "StageGallerySnapshot",
    "collect_stage_gallery_snapshot",
    "show_stage_gallery",
]
