# canvas_mvc/views/canvas_widget_view.py
import logging
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter, QPixmap, QColor, QCursor
from PySide6.QtCore import Qt, Signal, QPointF, QSize
from screen_selector.selector.ui.styling.selection_style_settings import (
    SelectionStyleSettings,
)

# Предполагается, что ElementRendererView и EdgeRendererView находятся в том же каталоге
from .element_renderer_view import ElementRendererView
from .edge_renderer_view import EdgeRendererView

logger = logging.getLogger(__name__)


class CanvasWidgetView(QWidget):
    mouse_press_signal = Signal(object)
    mouse_move_signal = Signal(object)
    mouse_release_signal = Signal(object)
    mouse_wheel_signal = Signal(object)
    canvas_double_click_signal = Signal(object)
    element_double_clicked_signal = Signal(str)  # Передаем ID элемента

    def __init__(self, parent=None):
        super().__init__(parent)
        self.base_pixmap: QPixmap | None = (
            None  # Основное изображение, устанавливается контроллером
        )
        self.element_renderer = ElementRendererView()
        self.edge_renderer = EdgeRendererView()
        self._selection_style = SelectionStyleSettings()
        # применим стиль по умолчанию
        self.element_renderer.set_style(self._selection_style)
        self.edge_renderer.set_style(self._selection_style)

        # Данные, которые будут передаваться из контроллера для отрисовки
        self.elements_to_draw = {}
        self.selected_element_id = None
        self.source_node_highlight_id = None  # ID элемента, от которого тянется ребро
        self.edges_to_draw = []
        self.edge_paths_to_draw = None

        self.temp_edge_points = None  # (start_pos, current_pos)
        self.control_points_to_draw = (
            []
        )  # List of (center_qpointf, element_id, marker_type)
        self.temp_element_rect = None  # QRectF для временного элемента
        self.resize_handles_to_draw = None  # dict[ResizeHandleType, QRectF]

        self.setMouseTracking(True)
        self.setMinimumSize(800, 600)  # Как в старом canvas
        # Zoom/Pan state
        self.scale_factor = 1.0
        self.pan_offset = QPointF(0.0, 0.0)
        self._is_panning = False
        self._pan_start_pos = QPointF(0.0, 0.0)
        self._pan_origin_offset = QPointF(0.0, 0.0)
        self.cv_overlay_image = None
        self.cv_overlay_alpha = 128
        self.cv_overlay_stroke_width = 1
        self.cv_overlay_fill = True
        self.active_segment_line = None

    def set_base_pixmap(self, pixmap: QPixmap | None):
        """Устанавливает базовый QPixmap (фон)."""
        if pixmap:
            self.base_pixmap = pixmap.copy()
        else:
            # Создаем пустой QPixmap по размеру виджета, если фон None
            current_size = self.size()
            if not current_size.isEmpty():
                self.base_pixmap = QPixmap(current_size)
                self.base_pixmap.fill(Qt.GlobalColor.lightGray)
            else:
                self.base_pixmap = QPixmap()  # Пустой, если размер еще неизвестен
        self.adjustSize()  # Обновляем размеры содержимого для QScrollArea
        self.update()

    def update_render_data(
        self,
        elements=None,
        selected_id=None,
        source_node_id=None,
        edges=None,
        edge_paths=None,
        temp_edge=None,
        control_points=None,
        temp_element=None,
        resize_handles_data=None,
    ):
        """Обновляет данные, необходимые для отрисовки, и запрашивает перерисовку."""
        if elements is not None:
            self.elements_to_draw = elements
        self.selected_element_id = selected_id
        self.source_node_highlight_id = source_node_id
        if edges is not None:
            self.edges_to_draw = edges
        self.edge_paths_to_draw = edge_paths

        self.temp_edge_points = temp_edge
        self.control_points_to_draw = (
            control_points if control_points is not None else []
        )
        self.temp_element_rect = temp_element
        self.resize_handles_to_draw = resize_handles_data

        self.update()

    def paintEvent(self, event):
        """Основная логика отрисовки с учетом масштабирования (скроллинг через QScrollArea)."""
        super().paintEvent(event)

        widget_painter = QPainter(self)
        widget_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        widget_painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # widget_painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if self.base_pixmap is None or self.base_pixmap.isNull():
            widget_painter.fillRect(self.rect(), Qt.GlobalColor.lightGray)
            widget_painter.setPen(Qt.GlobalColor.black)
            widget_painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "No image loaded or widget not sized",
            )
            widget_painter.end()
            return

        # Масштабируем отрисовку; панорамирование выполняет QScrollArea, поэтому translate не используем
        widget_painter.scale(self.scale_factor, self.scale_factor)

        # Рисуем базовый фон
        widget_painter.drawPixmap(0, 0, self.base_pixmap)

        highlighted_ids = set()
        if self.source_node_highlight_id:
            highlighted_ids.add(self.source_node_highlight_id)

        # Рисуем элементы и ребра в координатах холста (до масштабирования)
        self.element_renderer.draw_elements(
            widget_painter,
            self.elements_to_draw,
            self.selected_element_id,
            highlighted_ids,
            scale_factor=self.scale_factor,
        )

        self.edge_renderer.draw_edges(
            widget_painter,
            self.edges_to_draw,
            self.elements_to_draw,
            edge_paths=self.edge_paths_to_draw,
            scale_factor=self.scale_factor,
        )

        if self.temp_edge_points:
            start_pos, current_pos = self.temp_edge_points
            self.edge_renderer.draw_phantom_edge(
                widget_painter, start_pos, current_pos, scale_factor=self.scale_factor
            )

        if self.temp_element_rect:
            self.element_renderer.draw_phantom_element(
                widget_painter, self.temp_element_rect, scale_factor=self.scale_factor
            )

        if self.resize_handles_to_draw:
            self.element_renderer.draw_resize_handles(
                widget_painter,
                self.resize_handles_to_draw,
                scale_factor=self.scale_factor,
            )
        if self.cv_overlay_image is not None:
            widget_painter.drawImage(0, 0, self.cv_overlay_image)
        if self.active_segment_line:
            pen = self.element_renderer._make_pen(
                QColor("#FF7F00"),
                self.element_renderer.base_highlight_width,
                Qt.PenStyle.SolidLine,
                scale_factor=self.scale_factor,
            )
            widget_painter.setPen(pen)
            p1, p2 = self.active_segment_line
            widget_painter.drawLine(p1, p2)

        widget_painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            # Панорамирование теперь управляется QScrollArea; отключаем внутренний режим
            self._is_panning = False
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            self.update()
        self.mouse_press_signal.emit(event)

    def mouseMoveEvent(self, event):
        # Панорамирование отключено; просто передаем событие дальше
        self.mouse_move_signal.emit(event)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        # Панорамирование отключено; курсор обычный
        self._is_panning = False
        self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
        self.update()
        self.mouse_release_signal.emit(event)
        super().mouseReleaseEvent(event)

    def set_active_segment_line(self, p1: QPointF, p2: QPointF):
        self.active_segment_line = (p1, p2)
        self.update()

    def clear_active_segment_line(self):
        self.active_segment_line = None
        self.update()

    def mouseDoubleClickEvent(self, event):
        # Передаём двойной клик контроллеру для завершения полигона и др.
        self.canvas_double_click_signal.emit(event)
        super().mouseDoubleClickEvent(event)

    def set_scale_factor(self, factor: float):
        """Устанавливает коэффициент масштабирования и обновляет геометрию для QScrollArea."""
        try:
            f = float(factor)
        except Exception:
            f = 1.0
        self.scale_factor = max(0.1, f)
        self.adjustSize()  # Обновляем sizeHint/размер для правильных скролл-баров
        self.update()

    def set_pan_offset(self, offset: QPointF):
        """Отключено: смещение панорамирования не используется (скроллит QScrollArea)."""
        self.pan_offset = QPointF(offset)
        self.update()

    def sizeHint(self) -> QSize:
        """Размер содержимого с учетом масштаба для корректной работы QScrollArea."""
        if self.base_pixmap and not self.base_pixmap.isNull():
            return QSize(
                int(self.base_pixmap.width() * self.scale_factor),
                int(self.base_pixmap.height() * self.scale_factor),
            )
        # Fallback: минимальный размер
        return self.minimumSize()

    def map_widget_to_canvas(self, point: QPointF) -> QPointF:
        """Преобразует координаты виджета в координаты холста (пиксмапа)."""
        if self.scale_factor == 0:
            return QPointF(point)
        # Скролл выполняется QScrollArea, здесь учитываем только масштаб
        return QPointF(point.x() / self.scale_factor, point.y() / self.scale_factor)

    def map_canvas_to_widget(self, point: QPointF) -> QPointF:
        """Преобразует координаты холста (пиксмапа) в координаты виджета."""
        return QPointF(point.x() * self.scale_factor, point.y() * self.scale_factor)

    def map_global_to_canvas(self, global_point) -> QPointF:
        """Преобразует глобальные экранные координаты в координаты холста."""
        gp = (
            global_point.toPoint() if hasattr(global_point, "toPoint") else global_point
        )
        local_qpoint = self.mapFromGlobal(gp)
        return self.map_widget_to_canvas(QPointF(local_qpoint))

    def set_custom_cursor(self, cursor_shape):
        """Устанавливает указанную форму курсора для виджета."""
        self.setCursor(QCursor(cursor_shape))

    def wheelEvent(self, event):
        """Зум по колесу: колесо управляет масштабом; Ctrl+колесо — прокрутка."""
        try:
            modifiers = event.modifiers()
        except Exception:
            modifiers = Qt.KeyboardModifier.NoModifier
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            # Передаем событие родителю (QScrollArea) для прокрутки
            event.ignore()
            return
        # Зум по умолчанию (без Ctrl)
        self.mouse_wheel_signal.emit(event)
        event.accept()
        # else удален: прокрутка Ctrl передается в QScrollArea
        # Сохраняем стандартную прокрутку через QScrollArea (Ctrl обработан выше)
        # super().wheelEvent(event)

    def set_selection_style(self, style: SelectionStyleSettings):
        """Применяет стиль выделения к CanvasWidgetView и его рендерерам."""
        self._selection_style = style
        if self.element_renderer:
            self.element_renderer.set_style(style)
        if self.edge_renderer:
            self.edge_renderer.set_style(style)
        self.update()

    def set_cv_overlay(
        self,
        base_size_w: int,
        base_size_h: int,
        roi_rect,
        mask_np,
        contours_list,
        color_bgr=(0, 255, 0),
    ):
        if base_size_w <= 0 or base_size_h <= 0:
            self.cv_overlay_image = None
            self.update()
            return
        import numpy as np
        import cv2

        overlay = np.zeros((base_size_h, base_size_w, 4), dtype=np.uint8)
        if mask_np is not None and roi_rect is not None:
            x = int(roi_rect.x())
            y = int(roi_rect.y())
            h = mask_np.shape[0]
            w = mask_np.shape[1]
            if w > 0 and h > 0:
                x0 = max(0, x)
                y0 = max(0, y)
                x1 = min(base_size_w, x + w)
                y1 = min(base_size_h, y + h)
                ww = x1 - x0
                hh = y1 - y0
                if ww > 0 and hh > 0:
                    mx0 = x0 - x
                    my0 = y0 - y
                    mx1 = mx0 + ww
                    my1 = my0 + hh
                    mask_view = mask_np[my0:my1, mx0:mx1]
                    b, g, r = int(color_bgr[0]), int(color_bgr[1]), int(color_bgr[2])
                    area = overlay[y0:y1, x0:x1]
                    area[..., 0] = b
                    area[..., 1] = g
                    area[..., 2] = r
                    if self.cv_overlay_fill:
                        area[..., 3] = (mask_view > 0).astype(
                            np.uint8
                        ) * self.cv_overlay_alpha
                    else:
                        area[..., 3] = 0
        if contours_list and roi_rect is not None:
            import cv2

            x = int(roi_rect.x())
            y = int(roi_rect.y())
            b, g, r = int(color_bgr[0]), int(color_bgr[1]), int(color_bgr[2])
            pts = []
            for c in contours_list:
                pts.append(c.reshape(-1, 2) + np.array([x, y]))
            for p in pts:
                cv2.polylines(
                    overlay,
                    [p.astype(np.int32)],
                    True,
                    (b, g, r, 255),
                    int(self.cv_overlay_stroke_width),
                )
        from PySide6.QtGui import QImage

        qimg = QImage(
            overlay.data,
            overlay.shape[1],
            overlay.shape[0],
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        )
        self.cv_overlay_image = qimg.copy()
        self.update()

    def clear_cv_overlay(self):
        self.cv_overlay_image = None
        self.update()
