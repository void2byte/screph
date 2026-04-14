"""
Модуль для вырезки и сохранения сегментов.

Содержит логику извлечения сегмента из изображения по контуру,
создания PNG с прозрачным фоном и сохранения в результаты.

Использует сервисы для разделения ответственности:
- SegmentExtractionService: извлечение сегментов
- SegmentPersistenceService: сохранение на диск
- SegmentUIService: генерация превью
- SegmentNotificationService: уведомления пользователя
"""

import logging
import datetime
import json
from pathlib import Path
from typing import Optional, Tuple, List
import cv2
import numpy as np
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import Qt, QRectF
from screen_selector.selector.domain.models import ScreenElement, ElementType
from screen_selector.cv.methods.core.output_modes import (
    build_output_preview_bundle,
    normalize_output_modes,
    primary_output_mode,
)
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.processing.image_processor import (
    apply_output_mode_rgba,
)

from screen_selector.cv.segmentation.services import (
    SegmentExtractionService,
    SegmentPersistenceService,
    SegmentUIService,
    SegmentNotificationService,
)
from .models import ExtractedSegment
from .models import register_region_with_view

logger = logging.getLogger(__name__)


class SegmentExtractor:
    """
    Извлекает сегменты из изображения и сохраняет как PNG с прозрачностью.

    Использует сервисы для разделения ответственности.
    """

    def __init__(self, panel):
        """
        Args:
            panel: Ссылка на CVPanel для доступа к UI и данным
        """
        self.panel = panel
        self._extraction_service = SegmentExtractionService()
        self._persistence_service = SegmentPersistenceService()
        self._ui_service = SegmentUIService()
        self._notification_service = SegmentNotificationService()
        self._last_rgba: Optional[np.ndarray] = None
        self._last_element_id: Optional[str] = None

    def _get_active_mode_key(self) -> str:
        return getattr(self.panel, "_full_image_mode", None) or get_current_algo_mode_key(
            self.panel
        )

    def extract_segment(self, contour_idx: int) -> Optional[np.ndarray]:
        """
        Вырезает сегмент по индексу контура.

        Args:
            contour_idx: Индекс контура в _full_image_contours

        Returns:
            np.ndarray: RGBA изображение или None при ошибке
        """
        from ..utils.roi import qimage_to_numpy_bgr

        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            logger.warning(f"SegmentExtractor: Неверный индекс контура {contour_idx}")
            return None

        contour = contours[contour_idx]

        # Получаем полное изображение
        base = self.panel.mw.canvas_view.base_pixmap
        if not base or base.isNull():
            logger.warning("SegmentExtractor: Нет изображения")
            return None

        # Конвертируем в numpy
        qimg = base.toImage()
        full_img_bgr = qimage_to_numpy_bgr(qimg)

        # Создаём маску для этого контура
        mask = np.zeros(full_img_bgr.shape[:2], dtype=np.uint8)
        cv2.drawContours(mask, [contour], -1, 255, -1)

        # Получаем bounding box
        x, y, w, h = cv2.boundingRect(contour)

        # Проверка границ изображения
        img_h, img_w = full_img_bgr.shape[:2]
        x = max(0, x)
        y = max(0, y)
        # Корректируем ширину и высоту, чтобы не выйти за пределы
        w = min(w, img_w - x)
        h = min(h, img_h - y)

        if w <= 0 or h <= 0:
            logger.warning(
                f"SegmentExtractor: Некорректные размеры сегмента {contour_idx} ({w}x{h})"
            )
            return None

        # Вырезаем область
        roi_bgr = full_img_bgr[y : y + h, x : x + w]
        roi_mask = mask[y : y + h, x : x + w]

        # Создаём RGBA изображение с прозрачностью
        b, g, r = cv2.split(roi_bgr)
        rgba = cv2.merge([r, g, b, roi_mask])

        return rgba

    def extract_and_update_panel(self, contour_idx: int) -> bool:
        """
        Извлекает сегмент и обновляет данные панели.

        Args:
            contour_idx: Индекс контура

        Returns:
            bool: True если успешно
        """
        contours = self.panel._full_image_contours
        if contours is None or contour_idx >= len(contours):
            return False

        contour = contours[contour_idx]
        rgba = self.extract_segment(contour_idx)

        if rgba is None:
            return False

        self._last_rgba = rgba

        x, y, w, h = cv2.boundingRect(contour)

        # Обновляем last_mask и last_contours
        roi_mask = rgba[..., 3]  # Альфа-канал как маска
        self.panel.last_mask = roi_mask
        self.panel.last_contours = [
            contour - np.array([x, y])
        ]  # Контур в локальных координатах
        self.panel.last_roi_rect = QRectF(x, y, w, h)  # Унифицируем с QRectF
        last_metrics = {"segment_idx": contour_idx, "width": w, "height": h}
        if self._get_active_mode_key() == "Text / OCR":
            try:
                fm = getattr(self.panel, "_full_image_metrics", None) or {}
                ocr_data = fm.get("ocr_data", [])
                if isinstance(ocr_data, list) and contour_idx < len(ocr_data):
                    item = ocr_data[contour_idx] or {}
                    last_metrics["ocr_text"] = str(item.get("text", "")).strip()
                    try:
                        last_metrics["ocr_confidence"] = float(item.get("conf", 0.0))
                    except Exception:
                        last_metrics["ocr_confidence"] = 0.0
                    box = item.get("box")
                    if isinstance(box, (list, tuple)) and len(box) == 4:
                        last_metrics["ocr_box"] = [
                            int(box[0]),
                            int(box[1]),
                            int(box[2]),
                            int(box[3]),
                        ]
            except Exception:
                pass
        self.panel.last_metrics = last_metrics

        # Показываем превью
        self._update_preview(rgba)

        # Обновляем метрику
        if self._get_active_mode_key() == "Text / OCR":
            text = ""
            try:
                text = str(self.panel.last_metrics.get("ocr_text", "")).strip()
            except Exception:
                text = ""
            conf = self.panel.last_metrics.get("ocr_confidence", None)
            if text:
                if conf is not None:
                    try:
                        conf_i = int(float(conf))
                    except Exception:
                        conf_i = None
                    if conf_i is not None:
                        self.panel.metrics_label.setText(
                            self.panel.tr(f"OCR: {text} ({conf_i}%)")
                        )
                    else:
                        self.panel.metrics_label.setText(self.panel.tr(f"OCR: {text}"))
                else:
                    self.panel.metrics_label.setText(self.panel.tr(f"OCR: {text}"))
            else:
                self.panel.metrics_label.setText(
                    self.panel.tr(f"OCR область #{contour_idx} ({w}x{h} px)")
                )
        else:
            self.panel.metrics_label.setText(
                self.panel.tr(f"Сегмент #{contour_idx} вырезан ({w}x{h} px)")
            )

        # Сохраняем в результаты
        self.save_segment(rgba, contour_idx)

        # Подсвечиваем выбранный контур
        self.highlight_contour(contour_idx)

        # Эмитим сигнал
        self.panel.result_ready.emit(
            {
                "mask": self.panel.last_mask,
                "contours": self.panel.last_contours,
                "segment_idx": contour_idx,
            }
        )

        # Создаём элемент на холсте и в графе, чтобы поведение совпадало с обычным ROI
        try:
            gm = getattr(self.panel.mw, "selection_manager", None)
            canvas = getattr(self.panel.mw, "canvas_controller", None)
            elem_id = None
            elem = None
            if gm is not None:
                try:
                    # Получаем режим геометрии (рамка или контур)
                    geometry_mode = "rect"  # По умолчанию
                    if hasattr(self.panel, "segment_geometry_box"):
                        try:
                            geometry_mode = (
                                self.panel.segment_geometry_box.currentData() or "rect"
                            )
                        except Exception:
                            pass

                    name = "CVSegment"
                    if self._get_active_mode_key() == "Text / OCR":
                        name = "OCRWord"

                    if geometry_mode == "polygon":
                        # Режим контура (лассо) — используем точки контура
                        approx = cv2.approxPolyDP(contour, 2.0, True)
                        pts = [(int(p[0][0]), int(p[0][1])) for p in approx]

                        if len(pts) >= 3:
                            xs = [px for px, py in pts]
                            ys = [py for px, py in pts]
                            elem = ScreenElement(
                                x1=min(xs),
                                y1=min(ys),
                                x2=max(xs),
                                y2=max(ys),
                                name=name,
                                element_type=ElementType.GENERIC,
                            )
                            setattr(elem, "geometry_type", "polygon")
                            setattr(elem, "geometry_data", pts)
                            logger.debug(
                                "SegmentExtractor: Создан polygon элемент с %d точками",
                                len(pts),
                            )
                        else:
                            # Fallback на rect если мало точек
                            elem = ScreenElement(
                                x1=int(x),
                                y1=int(y),
                                x2=int(x + w),
                                y2=int(y + h),
                                name=name,
                                element_type=ElementType.GENERIC,
                            )
                    else:
                        # Режим рамки — bounding box
                        elem = ScreenElement(
                            x1=int(x),
                            y1=int(y),
                            x2=int(x + w),
                            y2=int(y + h),
                            name=name,
                            element_type=ElementType.GENERIC,
                        )
                    if self._get_active_mode_key() == "Text / OCR":
                        try:
                            text = str(
                                self.panel.last_metrics.get("ocr_text", "")
                            ).strip()
                            if text:
                                setattr(elem, "ocr_text", text)
                        except Exception:
                            pass
                        try:
                            conf = self.panel.last_metrics.get("ocr_confidence", None)
                            if conf is not None:
                                setattr(elem, "ocr_confidence", conf)
                        except Exception:
                            pass

                    elem_id = gm.add_element(elem)
                    logger.info(
                        "SegmentExtractor: Добавлен ScreenElement (%s) для сегмента #%s с ID %s",
                        geometry_mode,
                        contour_idx,
                        elem_id,
                    )
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Ошибка добавления элемента сегмента в GraphManager: %s",
                        e,
                    )
            if elem is not None and elem_id:
                try:
                    if canvas is not None:
                        canvas.add_element(elem, skip_signal=False)
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Ошибка добавления элемента сегмента на Canvas: %s",
                        e,
                    )
                try:
                    gm.select_element(elem_id)
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Ошибка выделения элемента сегмента %s: %s",
                        elem_id,
                        e,
                    )

                # Создаём начальный вид с RGBA изображением сегмента
                self._last_element_id = elem_id
                self._create_segment_initial_view(elem, elem_id, rgba)

                try:
                    if hasattr(self.panel.mw, "selection_coordinator"):
                        # Пропускаем add_initial_view — мы уже создали вид выше
                        self.panel.mw.selection_coordinator.info.refresh_element_tree()
                        self.panel.mw.selection_coordinator.info.update_for_new_selection(
                            elem_id
                        )
                        self.panel.mw.mark_dirty()
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Ошибка обновления инфопанели для элемента %s: %s",
                        elem_id,
                        e,
                    )
                try:
                    if hasattr(self.panel.mw, "canvas_controller") and hasattr(
                        self.panel.mw.canvas_controller,
                        "voice_annotation_requested_on_canvas",
                    ):
                        self.panel.mw.canvas_controller.voice_annotation_requested_on_canvas.emit(
                            elem_id
                        )
                        logger.debug(
                            "SegmentExtractor: Запрошен запуск голосовой аннотации для элемента %s",
                            elem_id,
                        )
                except Exception as e:
                    logger.exception(
                        "SegmentExtractor: Ошибка запроса голосовой аннотации для элемента %s: %s",
                        elem_id,
                        e,
                    )
        except Exception as e:
            logger.exception(
                "SegmentExtractor: Общая ошибка создания элемента сегмента: %s", e
            )
        return True

    def _create_segment_initial_view(self, element, element_id: str, rgba: np.ndarray):
        """
        Создаёт начальный вид (view) для сегмента с использованием RGBA изображения.

        Args:
            element: ScreenElement объект
            element_id: ID элемента
            rgba: RGBA изображение сегмента (numpy array)
        """
        from datetime import datetime
        from screen_selector.selector.domain.models import (
            ImageAnnotationEntry,
        )

        try:
            if (
                not hasattr(self.panel.mw, "screenshot_manager")
                or not self.panel.mw.screenshot_manager
            ):
                logger.warning("SegmentExtractor: screenshot_manager не доступен")
                return

            mode = "auto"
            try:
                mode = self._get_output_mode()
            except Exception:
                mode = "auto"
            preview_rgba = self._make_preview_rgba(rgba, mode)

            save_path = self.panel.mw.screenshot_manager.save_segment_rgba_view(
                element_id, preview_rgba, filename_prefix="segment_view"
            )

            if save_path:
                view = register_region_with_view(rgba, mode or "auto", save_path)
                new_entry = ImageAnnotationEntry(
                    image_path=save_path,
                    timestamp=datetime.now().isoformat(),
                    annotation="0",
                    region_id=view.region_id,
                )
                element.image_series.append(new_entry)
                try:
                    props = getattr(element, "properties", None)
                    if isinstance(props, dict) and not props.get("primary_region_id"):
                        props["primary_region_id"] = view.region_id
                except Exception:
                    pass
                logger.info(
                    "SegmentExtractor: Создан начальный вид для сегмента %s: %s",
                    element_id,
                    save_path,
                )
            else:
                logger.warning(
                    "SegmentExtractor: Не удалось сохранить RGBA вид для сегмента %s",
                    element_id,
                )
        except Exception as e:
            logger.exception(
                "SegmentExtractor: Ошибка создания начального вида для сегмента %s: %s",
                element_id,
                e,
            )

    def _make_preview_rgba(self, rgba: np.ndarray, mode: Optional[str]) -> np.ndarray:
        return apply_output_mode_rgba(rgba, mode)

    def _get_output_modes(self) -> tuple[str, ...]:
        mode_key = self._get_active_mode_key()
        try:
            mpe = getattr(self.panel, "method_params_editor", None)
            if mpe:
                mpe.set_mode(mode_key)
                params = mpe.get_params() or {}
                return normalize_output_modes(params.get("output_mode"))
        except Exception:
            pass
        return ("binary",)

    def _get_output_mode(self) -> str:
        try:
            return primary_output_mode(self._get_output_modes())
        except Exception:
            return "binary"

    def _update_preview(self, rgba: np.ndarray):
        h, w = rgba.shape[:2]
        preview_qimg = None
        try:
            source_bgr = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
            mask = rgba[:, :, 3] if rgba.ndim == 3 and rgba.shape[2] >= 4 else None
            preview_qimg, _tiles = build_output_preview_bundle(
                source_bgr,
                mask,
                self._get_output_modes(),
            )
        except Exception:
            preview_qimg = None
        if preview_qimg is None:
            mode = self._get_output_mode()
            preview_rgba = self._make_preview_rgba(rgba, mode)
            preview_qimg = QImage(
                preview_rgba.data,
                w,
                h,
                preview_rgba.strides[0],
                QImage.Format.Format_RGBA8888,
            ).copy()
        self.panel.preview.setPixmap(
            QPixmap.fromImage(preview_qimg).scaled(
                self.panel.preview.width() or 400,
                self.panel.preview.height() or 300,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def save_segment(self, rgba_img: np.ndarray, segment_idx: int) -> Optional[str]:
        try:
            session_id = self.panel.session_id_edit.text() or "cv_session"
            mode = self._get_output_mode()

            contour = None
            contours = getattr(self.panel, "_full_image_contours", None) or []
            if 0 <= int(segment_idx) < len(contours):
                contour = contours[int(segment_idx)]

            if contour is not None:
                x, y, w, h = cv2.boundingRect(contour)
                area = float(cv2.contourArea(contour))
                moments = cv2.moments(contour)
                if moments.get("m00"):
                    cx = int(moments["m10"] / moments["m00"])
                    cy = int(moments["m01"] / moments["m00"])
                else:
                    cx, cy = x + w // 2, y + h // 2
            else:
                h, w = rgba_img.shape[:2]
                x, y = 0, 0
                area = float(np.count_nonzero(rgba_img[:, :, 3])) if rgba_img.ndim == 3 and rgba_img.shape[2] >= 4 else float(w * h)
                cx, cy = w // 2, h // 2
                contour = np.array(
                    [[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]],
                    dtype=np.int32,
                )

            segment = ExtractedSegment(
                contour_idx=int(segment_idx),
                rgba_image=rgba_img,
                bbox=(int(x), int(y), int(w), int(h)),
                area=area,
                center=(int(cx), int(cy)),
                contour=contour,
            )
            filepath = self._persistence_service.save_segment_png(
                segment,
                session_id,
                mode,
            )
            if not filepath:
                return None

            logger.info(f"SegmentExtractor: Сегмент сохранён: {filepath}")

            # Показываем toast-уведомление
            try:
                self._notification_service.show_segment_saved_toast(
                    self.panel, filepath
                )
            except Exception as e:
                logger.debug(f"SegmentExtractor: Не удалось показать toast: {e}")

            return filepath

        except Exception as e:
            logger.error(f"SegmentExtractor: Ошибка сохранения сегмента: {e}")
            # Показываем toast с ошибкой
            try:
                self._notification_service.show_extraction_error_toast(
                    self.panel, str(e)[:50]  # Ограничиваем длину сообщения
                )
            except Exception:
                pass
            return None

    def highlight_contour(self, contour_idx: int):
        """
        Подсвечивает выбранный контур на overlay.

        Args:
            contour_idx: Индекс контура для подсветки
        """
        contours = self.panel._full_image_contours
        if self.panel._full_image_mask is None or contours is None:
            return
        from screen_selector.cv.panel.overlay_selection import (
            render_single_contour,
        )

        render_single_contour(self.panel, contours, contour_idx)

    def highlight_all_contours(self, alpha: int = 100):
        """
        Подсвечивает все контуры разными цветами.

        Args:
            alpha: Прозрачность заливки (0-255)
        """
        contours = self.panel._full_image_contours
        if self.panel._full_image_mask is None or contours is None:
            return
        from screen_selector.cv.panel.overlay_selection import (
            render_all_contours,
        )

        render_all_contours(self.panel, contours, alpha=alpha)

    def extract_multiple_segments(self, indices: List[int]) -> List[bool]:
        """
        Извлекает несколько сегментов по списку индексов.

        Args:
            indices: Список индексов контуров для извлечения

        Returns:
            Список bool: True для успешно извлечённых сегментов
        """
        if not indices:
            return []

        results = []
        for idx in indices:
            try:
                ok = self.extract_and_update_panel(idx)
                results.append(ok)
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Ошибка извлечения сегмента #%s: %s", idx, e
                )
                results.append(False)

        # После извлечения всех — подсвечиваем все выбранные
        if any(results):
            successful_indices = [idx for idx, ok in zip(indices, results) if ok]
            self.highlight_selected_segments(successful_indices)

        logger.info(
            "SegmentExtractor: Извлечено %d/%d сегментов", sum(results), len(indices)
        )
        return results

    def highlight_selected_segments(
        self, indices: List[int], hover_idx: Optional[int] = None
    ):
        """
        Подсвечивает выбранные сегменты (синий цвет) и hover-сегмент (зелёный).

        Args:
            indices: Список индексов выбранных сегментов
            hover_idx: Индекс сегмента под курсором (опционально)
        """
        from screen_selector.cv.panel.overlay_selection import (
            render_selected_contours,
        )

        contours = self.panel._full_image_contours
        render_selected_contours(self.panel, contours, indices, hover_idx=hover_idx)

    def reapply_output_mode_for_last_segment(self) -> bool:
        mode_key = self._get_active_mode_key()
        mode = "binary"
        try:
            mpe = getattr(self.panel, "method_params_editor", None)
            if mpe:
                mpe.set_mode(mode_key)
                params = mpe.get_params() or {}
                mode = primary_output_mode(params.get("output_mode"))
        except Exception:
            mode = "binary"
        rgba = self._last_rgba
        need_rebuild_from_source = mode == "cutout"
        if rgba is None or need_rebuild_from_source:
            try:
                base = getattr(self.panel.mw, "canvas_view", None)
                base_pixmap = base.base_pixmap if base is not None else None
                mask = getattr(self.panel, "last_mask", None)
                rect = getattr(self.panel, "last_roi_rect", None)
                if (
                    base_pixmap is not None
                    and not base_pixmap.isNull()
                    and mask is not None
                    and rect is not None
                ):
                    from ..utils.roi import qimage_to_numpy_bgr

                    qimg = base_pixmap.toImage()
                    full_img_bgr = qimage_to_numpy_bgr(qimg)
                    x = max(0, int(rect.x()))
                    y = max(0, int(rect.y()))
                    w = max(0, int(rect.width()))
                    h = max(0, int(rect.height()))
                    img_h, img_w = full_img_bgr.shape[:2]
                    if w > 0 and h > 0 and x < img_w and y < img_h:
                        w = min(w, img_w - x)
                        h = min(h, img_h - y)
                        roi_bgr = full_img_bgr[y : y + h, x : x + w]
                        if roi_bgr.size and mask.shape[0] == h and mask.shape[1] == w:
                            b, g, r = cv2.split(roi_bgr)
                            rgba = cv2.merge([r, g, b, mask])
                            self._last_rgba = rgba
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Не удалось восстановить RGBA для повторного применения формата: %s",
                    e,
                )
        if rgba is None:
            logger.info(
                "SegmentExtractor: reapply_output_mode_for_last_segment вызван без доступного RGBA, ничего не делаем"
            )
            return False
        try:
            self._update_preview(rgba)
        except Exception as e:
            logger.exception(
                "SegmentExtractor: Ошибка обновления превью для последнего сегмента: %s",
                e,
            )
        segment_idx = None
        try:
            if isinstance(getattr(self.panel, "last_metrics", None), dict):
                segment_idx = self.panel.last_metrics.get("segment_idx")
        except Exception:
            segment_idx = None
        if segment_idx is not None:
            try:
                logger.info(
                    "SegmentExtractor: Пересохраняем сегмент #%s с новым форматом результата",
                    segment_idx,
                )
                self.save_segment(rgba, int(segment_idx))
            except Exception as e:
                logger.exception(
                    "SegmentExtractor: Ошибка пересохранения сегмента #%s: %s",
                    segment_idx,
                    e,
                )
        gm = None
        try:
            gm = getattr(self.panel.mw, "selection_manager", None)
        except Exception:
            gm = None
        element_id = self._last_element_id
        if not element_id:
            logger.info(
                "SegmentExtractor: Нет выбранного или последнего element_id для обновления вида сегмента"
            )
            return True
        try:
            element = gm.get_element_by_id(element_id) if gm is not None else None
        except Exception:
            element = None
        if element is None:
            logger.warning(
                "SegmentExtractor: Элемент %s не найден при попытке обновить вид сегмента",
                element_id,
            )
            return True
        try:
            if (
                not hasattr(self.panel.mw, "screenshot_manager")
                or not self.panel.mw.screenshot_manager
            ):
                logger.warning(
                    "SegmentExtractor: screenshot_manager не доступен при повторном применении формата результата"
                )
                return True
            mode = self._get_output_mode()
            preview_rgba = self._make_preview_rgba(rgba, mode)
            from datetime import datetime
            from screen_selector.selector.domain.models import (
                ImageAnnotationEntry,
            )

            save_path = self.panel.mw.screenshot_manager.save_segment_rgba_view(
                element_id,
                preview_rgba,
                filename_prefix="segment_view",
            )
            if not save_path:
                logger.warning(
                    "SegmentExtractor: save_segment_rgba_view вернул None для элемента %s",
                    element_id,
                )
                return True
            existing = getattr(element, "image_series", []) or []
            updated = False
            old_paths = []
            for idx, entry in enumerate(list(existing)):
                try:
                    ann = getattr(entry, "annotation", "")
                    path = getattr(entry, "image_path", "")
                except Exception:
                    continue
                if ann == "0" and "segment_view_" in str(path):
                    if not updated:
                        old_paths.append(path)
                        entry.image_path = save_path
                        updated = True
                    else:
                        old_paths.append(path)
                        try:
                            existing.pop(idx)
                        except Exception:
                            pass
            if not updated:
                new_entry = ImageAnnotationEntry(
                    image_path=save_path,
                    timestamp=datetime.now().isoformat(),
                    annotation="0",
                )
                existing.append(new_entry)
            try:
                element.image_series = existing
            except Exception:
                pass
            try:
                import os

                for p in old_paths:
                    try:
                        if p and os.path.exists(p):
                            os.remove(p)
                    except Exception:
                        pass
            except Exception:
                pass
            logger.info(
                "SegmentExtractor: Вид сегмента %s обновлён для формата результата '%s': %s",
                element_id,
                mode,
                save_path,
            )
            if hasattr(self.panel.mw, "selection_coordinator"):
                try:
                    self.panel.mw.selection_coordinator.info.refresh_element_tree()
                    selected_id = None
                    try:
                        if gm is not None:
                            selected_id = getattr(gm, "selected_element_id", None)
                    except Exception:
                        selected_id = None
                    if selected_id:
                        self.panel.mw.selection_coordinator.info.update_for_new_selection(
                            selected_id
                        )
                except Exception:
                    pass
                self.panel.mw.mark_dirty()
        except Exception as e:
            logger.exception(
                "SegmentExtractor: Ошибка обновления вида сегмента %s: %s",
                element_id,
                e,
            )
        return True


def update_suggested_roi_overlay(panel):
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    if not panel.show_overlay_chk.isChecked():
        from screen_selector.cv.widgets.overlay import (
            clear_overlay as cv_clear_overlay,
        )

        cv_clear_overlay(panel)
        return
    contours = getattr(panel, "_full_image_contours", None)
    if not contours:
        from screen_selector.cv.widgets.overlay import (
            clear_overlay as cv_clear_overlay,
        )

        cv_clear_overlay(panel)
        return
    h = base.height()
    w = base.width()
    alpha = int(panel.alpha_slider.value())
    hover_idx = getattr(panel, "_hover_suggested_idx", None)
    geometry_mode = "rect"
    if hasattr(panel, "segment_geometry_box"):
        try:
            geometry_mode = panel.segment_geometry_box.currentData() or "rect"
        except Exception:
            geometry_mode = "rect"
    bboxes = []
    if geometry_mode == "polygon":
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            bboxes.append((x, y, bw, bh))
        qimg = SegmentUIService.create_overlay_image(
            width=w,
            height=h,
            contours=contours,
            selected_idx=None,
            hover_idx=hover_idx,
            alpha=alpha,
        )
    else:
        overlay = np.zeros((h, w, 4), dtype=np.uint8)
        b = int(panel.color_b.value())
        g = int(panel.color_g.value())
        r = int(panel.color_r.value())
        stroke = max(1, int(panel.stroke_width.value()))
        for idx, contour in enumerate(contours):
            x, y, bw, bh = cv2.boundingRect(contour)
            bboxes.append((x, y, bw, bh))
            rect_alpha = alpha
            if hover_idx is not None and idx == hover_idx:
                rect_alpha = min(255, alpha + 80)
            cv2.rectangle(
                overlay, (x, y), (x + bw, y + bh), (b, g, r, rect_alpha), thickness=-1
            )
            cv2.rectangle(
                overlay, (x, y), (x + bw, y + bh), (b, g, r, 255), thickness=stroke
            )
        qimg = QImage(
            overlay.data, w, h, overlay.strides[0], QImage.Format.Format_RGBA8888
        )
    panel._suggested_roi_bboxes = bboxes
    panel.mw.canvas_view.cv_overlay_image = qimg.copy()
    panel.mw.canvas_view.update()
