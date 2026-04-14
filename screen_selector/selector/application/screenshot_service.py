import os
import logging
from datetime import datetime
from typing import Optional
from PySide6.QtCore import QObject, Signal, QTimer, QRect, QRectF, QPointF
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QPixmap, QImage, QPainter, QPainterPath, QPolygonF, QColor

from screen_selector.selector.domain.models import ScreenElement

import re  # <--- Добавлен импорт re

logger = logging.getLogger(__name__)


class ScreenshotService(QObject):
    """Сервис для управления созданием и обработкой скриншотов."""

    screenshot_ready = Signal(QPixmap)  # Для нового проекта (F5)
    annotation_screenshot_ready = Signal(QPixmap, str)  # Для обновления фона (Ctrl+S)
    status_update = Signal(str)

    def __init__(self, main_window, session_data_path, parent=None):
        super().__init__(parent)
        self.main_window = (
            main_window  # Ссылка на главное окно для минимизации/восстановления
        )
        self.session_data_path = session_data_path

        self.new_project_timer = QTimer(self)
        self.new_project_timer.setSingleShot(True)
        self.new_project_timer.timeout.connect(self._process_new_project_screenshot)

        self.annotation_timer = QTimer(self)
        self.annotation_timer.setSingleShot(True)
        self.annotation_timer.timeout.connect(self._process_annotation_screenshot)

        self._ensure_dir(self.session_data_path)

    def _ensure_dir(self, dir_path: str):
        if not os.path.exists(dir_path):
            try:
                os.makedirs(dir_path)
                logger.info(f"Создана директория: {dir_path}")
            except OSError as e:
                logger.error(f"Не удалось создать директорию {dir_path}: {e}")
                # Сообщение об ошибке можно также передать через status_update или напрямую в main_window
                if self.main_window:
                    QMessageBox.critical(
                        self.main_window,
                        self.tr("Ошибка создания директории"),
                        f"Не удалось создать директорию для данных сессии: {dir_path}\n{e}",
                    )

    def _take_full_screen_screenshot(self) -> QPixmap | None:
        screen = QApplication.primaryScreen()
        if not screen:
            logger.error("Не удалось получить доступ к основному экрану.")
            self.status_update.emit("Ошибка: Не удалось получить доступ к экрану.")
            if self.main_window:
                self.main_window.showNormal()
                self.main_window.activateWindow()
            return None
        return screen.grabWindow(0)

    def request_new_project_screenshot(self):
        """Инициирует создание скриншота для нового проекта (F5)."""
        if self.main_window:
            self.main_window.showMinimized()
        self.status_update.emit("Подготовка нового проекта... Через 0.5 сек.")
        self.new_project_timer.start(500)

    def _process_new_project_screenshot(self):
        pixmap = self._take_full_screen_screenshot()
        if pixmap:
            logger.info("Скриншот для нового проекта создан.")
            self.screenshot_ready.emit(pixmap)
            # Восстановление окна будет обработано в MainWindow после получения сигнала
        else:
            self.status_update.emit("Ошибка создания скриншота для нового проекта.")
            if self.main_window:
                self.main_window.showNormal()
                self.main_window.activateWindow()

    def request_annotation_screenshot(self):
        """Инициирует создание скриншота для обновления фона (Ctrl+Alt+S)."""
        if self.main_window:
            self.main_window.showMinimized()
        self.status_update.emit("Подготовка скриншота для аннотации... Через 0.3 сек.")
        self.annotation_timer.start(300)

    def _process_annotation_screenshot(self):
        pixmap = self._take_full_screen_screenshot()
        if pixmap:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            filename = f"anno_sc_{timestamp}.png"
            filepath = os.path.join(self.session_data_path, filename)
            # PNG компрессия из настроек
            try:
                sm = self.main_window.settings_manager
                png_comp = int(sm.get_setting("files.png_compression", 6))
            except Exception:
                png_comp = 6
            if not pixmap.save(filepath, "PNG", png_comp):
                logger.error(f"Не удалось сохранить скриншот в {filepath}")
                self.status_update.emit(f"Ошибка сохранения скриншота: {filename}")
                if self.main_window:
                    self.main_window.Show()
                    self.main_window.activateWindow()
            else:
                logger.info(f"Скриншот для аннотации сохранен: {filepath}")
                self.status_update.emit(f"Скриншот для аннотации сохранен: {filename}")
                self.annotation_screenshot_ready.emit(pixmap, filepath)
                # Восстановление окна будет обработано в MainWindow
        else:
            self.status_update.emit("Ошибка создания скриншота для аннотации.")
            if self.main_window:
                self.main_window.showNormal()
                self.main_window.activateWindow()

    def capture_element_view(
        self, element: ScreenElement, filename_prefix: str, source_pixmap: QPixmap
    ) -> Optional[str]:
        """
        Захватывает область, соответствующую элементу ScreenElement, из предоставленного source_pixmap и сохраняет ее как отдельное изображение.
        Для сложных форм создаётся PNG с альфой: снаружи формы — прозрачность.
        Возвращает путь к сохраненному изображению или None в случае ошибки.
        """
        if not element:
            logger.warning("Попытка захвата вида для None элемента.")
            return None

        if not source_pixmap or source_pixmap.isNull():
            logger.error(
                f"source_pixmap не предоставлен или невалиден для захвата вида элемента {element.id if element else 'UNKNOWN'}. Обрезка невозможна."
            )
            return None

        rect = QRect(element.x1, element.y1, element.width, element.height)
        if rect.isNull() or not rect.isValid():
            logger.warning(
                f"Недопустимый прямоугольник для элемента {element.id}: {rect.x()},{rect.y()} {rect.width()}x{rect.height()}"
            )
            return None

        # Пересечение с источником
        source_rect = source_pixmap.rect()
        intersection_rect = rect.intersected(source_rect)
        if intersection_rect.isNull() or not intersection_rect.isValid():
            logger.error(
                f"Элемент {element.id} полностью вне границ предоставленного изображения. Обрезка невозможна."
            )
            return None

        # PNG компрессия
        try:
            sm = self.main_window.settings_manager
            png_comp = int(sm.get_setting("files.png_compression", 6))
        except Exception:
            png_comp = 6

        # Готовим целевой ARGB32 с прозрачностью
        w, h = intersection_rect.width(), intersection_rect.height()
        result_img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        result_img.fill(QColor(0, 0, 0, 0))

        painter = QPainter(result_img)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # Построение клипа по форме (локальные координаты внутри intersection_rect)
        path = QPainterPath()
        gtype = getattr(element, "geometry_type", "rect")
        gdata = getattr(element, "geometry_data", None)
        lx = intersection_rect.x() - element.x1
        ly = intersection_rect.y() - element.y1
        if gtype == "ellipse":
            path.addEllipse(QRectF(lx, ly, element.width, element.height))
        elif gtype == "polygon" and gdata:
            pts = [
                QPointF(
                    float(x) - intersection_rect.x(), float(y) - intersection_rect.y()
                )
                for (x, y) in gdata
            ]
            path.addPolygon(QPolygonF(pts))
        elif gtype == "path" and gdata:
            pts = [QPointF(float(x), float(y)) for (x, y) in gdata]
            if len(pts) >= 2:
                # Локальные координаты
                lpts = [
                    QPointF(
                        p.x() - intersection_rect.x(), p.y() - intersection_rect.y()
                    )
                    for p in pts
                ]
                path.moveTo(lpts[0])
                for p in lpts[1:]:
                    path.lineTo(p)
                path.closeSubpath()  # Замыкаем для вырезки области
        else:
            # Прямоугольник — клип по intersection_rect
            path.addRect(QRectF(0, 0, w, h))

        painter.setClipPath(path)
        # Рисуем исходный скриншот со сдвигом так, чтобы нужная область попала в (0,0)-(w,h)
        painter.drawPixmap(
            -intersection_rect.x(), -intersection_rect.y(), source_pixmap
        )
        painter.end()

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_element_id_part = re.sub(r"[^a-zA-Z0-9_-]", "_", str(element.id))
        file_name = f"{filename_prefix}_{safe_element_id_part}_{timestamp}.png"
        save_path = os.path.join(self.session_data_path, file_name)

        if result_img.save(save_path, "PNG", png_comp):
            logger.info(
                f"Изображение вида элемента '{element.id}' сохранено в: {save_path}"
            )
            return save_path
        else:
            logger.error(
                f"Не удалось сохранить изображение вида элемента '{element.id}' в: {save_path}"
            )
            return None

    def save_segment_rgba_view(
        self, element_id: str, rgba_array, filename_prefix: str = "segment_view"
    ) -> Optional[str]:
        """
        Сохраняет готовое RGBA изображение сегмента как view элемента.

        Args:
            element_id: ID элемента
            rgba_array: numpy array (H, W, 4) с RGBA данными
            filename_prefix: Префикс имени файла

        Returns:
            Путь к сохранённому файлу или None
        """
        import numpy as np

        if rgba_array is None or not hasattr(rgba_array, "shape"):
            logger.warning(
                f"save_segment_rgba_view: Невалидный rgba_array для элемента {element_id}"
            )
            return None

        if len(rgba_array.shape) != 3 or rgba_array.shape[2] != 4:
            logger.warning(
                f"save_segment_rgba_view: rgba_array должен быть (H, W, 4), получен {rgba_array.shape}"
            )
            return None

        h, w = rgba_array.shape[:2]

        # PNG компрессия из настроек
        try:
            sm = self.main_window.settings_manager
            png_comp = int(sm.get_setting("files.png_compression", 6))
        except Exception:
            png_comp = 6

        # Конвертируем numpy RGBA в QImage
        # rgba_array — это (R, G, B, A), нужно перевести в формат Qt
        try:
            # Убеждаемся что данные contiguous
            rgba_contiguous = np.ascontiguousarray(rgba_array)

            qimg = QImage(
                rgba_contiguous.data,
                w,
                h,
                w * 4,  # bytes per line
                QImage.Format_RGBA8888,
            )
            # Создаём копию чтобы данные не потерялись
            qimg = qimg.copy()

        except Exception as e:
            logger.error(f"save_segment_rgba_view: Ошибка конвертации в QImage: {e}")
            return None

        # Генерируем имя файла
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe_element_id_part = re.sub(r"[^a-zA-Z0-9_-]", "_", str(element_id))
        file_name = f"{filename_prefix}_{safe_element_id_part}_{timestamp}.png"
        save_path = os.path.join(self.session_data_path, file_name)

        if qimg.save(save_path, "PNG", png_comp):
            logger.info(
                f"RGBA вид сегмента для элемента '{element_id}' сохранён в: {save_path}"
            )
            return save_path
        else:
            logger.error(
                f"Не удалось сохранить RGBA вид сегмента для элемента '{element_id}' в: {save_path}"
            )
            return None

