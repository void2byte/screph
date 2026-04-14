"""
Модуль с виджетом-лупой для увеличения области под курсором.
"""

import logging
import numpy as np
from PySide6.QtCore import Qt, QPoint, QTimer, QRectF, QPointF, QSize, QEvent
from PySide6.QtWidgets import QWidget, QApplication, QLabel
from PySide6.QtGui import (
    QPainter,
    QPen,
    QColor,
    QPixmap,
    QPainterPath,
    QImage,
    QGuiApplication,
)
from PySide6 import QtCore

logger = logging.getLogger(__name__)


class MagnifierWidget(QWidget):
    """Виджет-лупа для увеличения области под курсором"""

    position_changed = QtCore.Signal(
        QPointF
    )  # Сигнал об изменении глобальной позиции курсора
    visibility_changed = QtCore.Signal(bool)  # Сигнал об изменении видимости лупы

    def __init__(
        self,
        parent=None,
        initial_size: QSize = QSize(200, 200),
        zoom_factor=3.0,
        offset: QPoint = QPoint(150, 150),
    ):
        super().__init__(parent)
        self.zoom_factor = max(1.0, zoom_factor)  # Убедимся, что zoom_factor >= 1
        self.current_pixmap = (
            None  # Исходный pixmap для увеличения (например, скриншот)
        )
        self.global_target_cursor_pos = (
            None  # Глобальная позиция, вокруг которой центрируемся
        )

        self.selection_rect_global = (
            None  # Прямоугольник выделения в глобальных координатах pixmap
        )
        self.is_grid_visible = False
        self.grid_pixel_size = 20  # Размер "пикселя" сетки на оригинальном изображении

        self.is_intended_to_be_visible = False  # Флаг, должна ли лупа быть видимой

        self.offset = offset  # Смещение лупы относительно курсора

        self.setFixedSize(initial_size)
        self.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        # WA_NoSystemBackground может быть не нужен при WA_TranslucentBackground, но оставим для совместимости
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        if parent:
            parent.installEventFilter(self)

        # Стиль для круглой рамки (радиус должен быть половиной размера виджета)
        border_radius = self.width() // 2
        self.setStyleSheet(f"""
            MagnifierWidget {{
                background-color: transparent;
                border: 2px solid #3498db;
                border-radius: {border_radius}px;
            }}
        """)

        logger.debug(
            f"MagnifierWidget инициализирован с размером {initial_size} и zoom_factor={self.zoom_factor}"
        )

    def set_pixmap(self, pixmap: QPixmap):
        """Устанавливает pixmap, который будет увеличиваться."""
        if pixmap is None or pixmap.isNull():
            logger.debug(
                "MagnifierWidget: Попытка установить пустой pixmap. Лупа будет скрыта."
            )
            self.current_pixmap = None
            if self.isVisible():
                self.hide_widget()
        else:
            logger.debug(
                f"MagnifierWidget: Установлен новый pixmap размером {pixmap.size()}"
            )
            self.current_pixmap = pixmap
            if self.is_intended_to_be_visible:
                self.show_widget()
        self.update()  # Запросить перерисовку

    def update_position_and_show(self, global_cursor_pos: QPointF):
        """Обновляет позицию лупы, используя старую логику позиционирования и обработки краев."""
        self.is_intended_to_be_visible = True
        # В старой логике self.global_target_cursor_pos не использовался так явно для расчетов ниже,
        # но сохраним его для консистентности с сигналами и другими частями, если они есть.
        self.global_target_cursor_pos = global_cursor_pos

        if not self.current_pixmap or self.current_pixmap.isNull():
            logger.debug(
                "MagnifierWidget.update_position_and_show: pixmap отсутствует, лупа не будет показана/обновлена."
            )
            if self.isVisible():
                self.hide_widget()
            return

        cursor_p = global_cursor_pos.toPoint()  # Старая логика работала с QPoint
        widget_width = self.width()
        widget_height = self.height()

        # Логика позиционирования и обработки краев из старого файла
        x = cursor_p.x() + 20  # Смещение от курсора вправо
        y = cursor_p.y() - widget_height - 20  # Размещаем над курсором со смещением

        # Проверяем, не выходит ли лупа за границы основного экрана
        # Используем QApplication.primaryScreen().geometry() как в старой логике
        screen_rect = QApplication.primaryScreen().geometry()

        if x + widget_width > screen_rect.right():
            # Если выходит справа, перемещаем влево от курсора
            x = cursor_p.x() - widget_width - 20
        if y < screen_rect.top():
            # Если выходит сверху, перемещаем вниз от курсора
            y = cursor_p.y() + 20

        # Старая логика не имела явных проверок для левого и нижнего края после "перепрыгивания".
        # Чтобы полностью соответствовать, оставляем так.
        # Однако, для большей надежности можно добавить:
        # if x < screen_rect.left(): x = screen_rect.left()
        # if y + widget_height > screen_rect.bottom(): y = screen_rect.bottom() - widget_height
        # Но пока строго по старой логике.

        new_pos = QPoint(x, y)  # Конечная позиция QPoint
        self.move(new_pos)

        if not self.isVisible():
            self.show_widget()
        else:
            self.update()  # Если уже видима, просто перерисовать

        self.position_changed.emit(
            global_cursor_pos
        )  # Сигнал все еще использует QPointF

    def show_widget(self):
        """Показывает виджет лупы, если это целесообразно."""
        if (
            self.is_intended_to_be_visible
            and self.current_pixmap
            and not self.current_pixmap.isNull()
        ):
            if not self.isVisible():
                super().show()
                self.visibility_changed.emit(True)
                logger.debug("MagnifierWidget: Показан.")
            self.update()  # Обновить содержимое
        else:
            logger.debug(
                "MagnifierWidget: Условия для показа не выполнены (not intended or no pixmap)."
            )

    def hide_widget(self):
        """Скрывает виджет лупы."""
        self.is_intended_to_be_visible = False  # Важно сбросить флаг
        if self.isVisible():
            super().hide()
            self.visibility_changed.emit(False)
            logger.debug("MagnifierWidget: Скрыт.")

    def toggle_visibility(self, global_cursor_pos_for_showing: QPointF = None):
        """Переключает видимость лупы."""
        if self.isVisible():
            self.hide_widget()
        else:
            if global_cursor_pos_for_showing is not None:
                self.update_position_and_show(global_cursor_pos_for_showing)
            # Если позиция не дана, а мы хотим показать, нужна логика по умолчанию
            # (например, центр экрана или последняя известная позиция). Пока требуем позицию.
            elif self.current_pixmap and not self.current_pixmap.isNull():
                logger.warning(
                    "MagnifierWidget.toggle_visibility: Попытка показать лупу без указания позиции курсора."
                )
                # Можно использовать QCursor.pos() как крайний случай, если разрешено
                # current_screen_pos = QCursor.pos()
                # self.update_position_and_show(QPointF(current_screen_pos))
            else:
                logger.warning(
                    "MagnifierWidget.toggle_visibility: Невозможно показать лупу без pixmap."
                )

    # --- Методы для настройки внешнего вида ---
    def set_widget_size(self, size: int):
        """Устанавливает размер виджета лупы (квадратный)."""
        if size > 0:
            self.setFixedSize(size, size)
            border_radius = size // 2
            self.setStyleSheet(f"""
                MagnifierWidget {{
                    background-color: transparent;
                    border: 2px solid #3498db;
                    border-radius: {border_radius}px;
                }}
            """)
            self.update()
            logger.debug(f"MagnifierWidget: Установлен размер {size}x{size}")

    def set_zoom_factor(self, factor: float):
        """Устанавливает коэффициент увеличения."""
        if factor >= 1.0:
            self.zoom_factor = factor
            self.update()
            logger.debug(f"MagnifierWidget: Установлен zoom_factor={factor}")

    def set_grid_visible(self, visible: bool):
        """Включает/выключает отображение сетки."""
        if self.is_grid_visible != visible:
            self.is_grid_visible = visible
            self.update()
            logger.debug(
                f"MagnifierWidget: Сетка стала {'видимой' if visible else 'скрытой'}"
            )

    def set_grid_pixel_size(self, pixel_size_on_original: int):
        """Устанавливает "реальный" размер пикселя для сетки на оригинальном изображении."""
        if pixel_size_on_original > 0:
            self.grid_pixel_size = pixel_size_on_original
            if self.is_grid_visible:
                self.update()
            logger.debug(
                f"MagnifierWidget: Установлен grid_pixel_size={pixel_size_on_original}"
            )

    def set_selection_rect_global(self, rect_global: QRectF = None):
        """Устанавливает прямоугольник выделения (в глобальных координатах исходного pixmap)."""
        if self.selection_rect_global != rect_global:
            self.selection_rect_global = rect_global
            self.update()
            logger.debug(
                f"MagnifierWidget: Установлен selection_rect_global={rect_global}"
            )

    def global_to_pixmap_coordinates(self, global_pos: QPointF) -> QPointF:
        """
        Преобразует глобальные координаты экрана в координаты внутри pixmap.
        Учитывает, что pixmap отображается на холсте в позиции (0,0) без масштабирования.
        """
        # Пытаемся найти canvas через main_window
        main_window = self.parent()
        if not main_window or not hasattr(main_window, "canvas_view"):
            logger.warning(
                "Не удалось найти main_window или canvas_view для преобразования координат"
            )
            return global_pos

        canvas_widget = main_window.canvas_view
        if not canvas_widget:
            logger.warning("canvas_view в main_window не найден или None")
            return global_pos

        # Преобразуем глобальные координаты экрана в координаты холста с учетом трансформаций
        canvas_pos = canvas_widget.map_global_to_canvas(global_pos)

        # Проверяем, что точка находится в пределах видимого холста (не строго обязательно)
        widget_point = canvas_widget.map_canvas_to_widget(canvas_pos)
        if not canvas_widget.rect().contains(
            QPoint(int(widget_point.x()), int(widget_point.y()))
        ):
            logger.debug(
                f"Точка {widget_point} вне видимой области виджета {canvas_widget.rect()}"
            )
            # Продолжаем преобразование, так как зум/пан могут выводить вне видимой области

        # Координаты на холсте соответствуют координатам исходного pixmap до масштабирования
        return QPointF(canvas_pos)

    def paintEvent(self, event: QEvent):
        """Обработчик события отрисовки виджета."""
        painter = QPainter()
        try:
            painter.begin(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

            # Создаем круглый вырез для нашего изображения
            path = QPainterPath()
            # Преобразуем QRect в QRectF для addEllipse
            widget_rect_f = QRectF(
                self.rect().adjusted(0, 0, -1, -1)
            )  # adjusted для границы
            path.addEllipse(widget_rect_f)
            painter.setClipPath(path)

            # Заливка фона (на случай, если pixmap меньше виджета или его нет)
            painter.fillRect(self.rect(), QColor(Qt.GlobalColor.lightGray))

            if (
                not self.current_pixmap
                or self.current_pixmap.isNull()
                or not self.global_target_cursor_pos
            ):
                # Выходим, если нет pixmap или позиции курсора
                return

            # 1. Преобразуем глобальные координаты курсора в координаты pixmap
            pixmap_cursor_pos = self.global_to_pixmap_coordinates(
                self.global_target_cursor_pos
            )
            cursor_pos = QPoint(int(pixmap_cursor_pos.x()), int(pixmap_cursor_pos.y()))

            # 2. Вычисляем размер области под курсором, которую нужно увеличить
            source_width = int(self.width() / self.zoom_factor)
            source_height = int(self.height() / self.zoom_factor)

            # 3. Вычисляем верхний левый угол области с центром под курсором
            source_x = cursor_pos.x() - source_width // 2
            source_y = cursor_pos.y() - source_height // 2

            # 5. Создаем исходный прямоугольник для увеличения
            source_rect = QRectF(source_x, source_y, source_width, source_height)

            # 6. Целевая область - весь виджет
            target_rect = QRectF(self.rect())

            # 7. Отрисовка увеличенного изображения
            painter.drawPixmap(target_rect, self.current_pixmap, source_rect)

            # 8. Отрисовка сетки, если включена
            if self.is_grid_visible:
                self._draw_grid(painter, source_rect)

            # 9. Отрисовка рамки
            border_pen = QPen(QColor("#3498db"), 2)
            painter.setPen(border_pen)
            painter.drawPath(path)

            # 10. Отрисовка центрального перекрестия
            center_x = self.width() / 2
            center_y = self.height() / 2
            crosshair_pen = QPen(QColor("red"), 1)
            painter.setPen(crosshair_pen)
            painter.drawLine(
                int(center_x - 5), int(center_y), int(center_x + 5), int(center_y)
            )
            painter.drawLine(
                int(center_x), int(center_y - 5), int(center_x), int(center_y + 5)
            )

        finally:
            if painter.isActive():
                painter.end()

    def _draw_grid(self, painter: QPainter, source_rect_on_pixmap: QRectF):
        # Отрисовка сетки
        pen = QPen(QColor(128, 128, 128, 100), 0.5)  # Полупрозрачная серая сетка
        painter.setPen(pen)

        # Шаг сетки на увеличенном изображении (в пикселях виджета лупы)
        grid_step_on_widget = self.grid_pixel_size * self.zoom_factor

        # Начальные смещения для линий сетки, чтобы они соответствовали пикселям оригинала
        # dx/dy - смещение source_rect.topLeft() относительно глобальной сетки пикселей
        start_x_offset_on_widget = (
            grid_step_on_widget
            - (source_rect_on_pixmap.x() * self.zoom_factor) % grid_step_on_widget
        ) % grid_step_on_widget
        start_y_offset_on_widget = (
            grid_step_on_widget
            - (source_rect_on_pixmap.y() * self.zoom_factor) % grid_step_on_widget
        ) % grid_step_on_widget

        # Вертикальные линии
        x = start_x_offset_on_widget
        while x < self.width():
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            x += grid_step_on_widget

        # Горизонтальные линии
        y = start_y_offset_on_widget
        while y < self.height():
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
            y += grid_step_on_widget
