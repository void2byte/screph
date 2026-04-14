"""
Сервисы для модуля сегментации.

Разделение ответственности:
- SegmentExtractionService: извлечение сегментов из изображения
- SegmentPersistenceService: сохранение сегментов на диск
- SegmentUIService: обновление UI (превью, overlay)

Это улучшает тестируемость и уменьшает связанность с UI.
"""

import logging
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Tuple
import json
import cv2
import numpy as np
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtCore import Qt

from .models import ExtractedSegment
from screen_selector.selector.domain.result_models import ResultManifest
from screen_selector.selector.persistence.artifact_store import ArtifactStore
from vision.cv_store.paths import get_cv_results_dir
from vision.cv_store.store import save_result

logger = logging.getLogger(__name__)


class SegmentExtractionService:
    """
    Сервис для извлечения сегментов из изображения.

    Не зависит от UI, работает только с numpy arrays.
    """

    @staticmethod
    def extract_segment(
        image_bgr: np.ndarray, contour: np.ndarray, contour_idx: int
    ) -> Optional[ExtractedSegment]:
        """
        Извлекает сегмент по контуру.

        Args:
            image_bgr: Исходное изображение в формате BGR (numpy array)
            contour: Контур для извлечения (numpy array)
            contour_idx: Индекс контура (для идентификации)

        Returns:
            ExtractedSegment или None при ошибке
        """
        try:
            # Получаем bounding box
            x, y, w, h = cv2.boundingRect(contour)

            # Проверка границ изображения
            img_h, img_w = image_bgr.shape[:2]
            x = max(0, x)
            y = max(0, y)
            w = min(w, img_w - x)
            h = min(h, img_h - y)

            if w <= 0 or h <= 0:
                logger.warning(
                    f"SegmentExtractionService: Некорректный размер сегмента {contour_idx}"
                )
                return None

            # Создаём маску для контура
            contour_mask = np.zeros(image_bgr.shape[:2], dtype=np.uint8)
            cv2.drawContours(contour_mask, [contour], -1, 255, -1)

            # Вырезаем область
            roi_bgr = image_bgr[y : y + h, x : x + w].copy()
            roi_mask = contour_mask[y : y + h, x : x + w].copy()

            # Создаём RGBA (RGB из BGR + Alpha из маски)
            b, g, r = cv2.split(roi_bgr)
            rgba = cv2.merge([r, g, b, roi_mask])

            # Вычисляем метрики
            area = cv2.contourArea(contour)
            M = cv2.moments(contour)
            if M["m00"] != 0:
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
            else:
                cx, cy = x + w // 2, y + h // 2

            return ExtractedSegment(
                contour_idx=contour_idx,
                rgba_image=rgba,
                bbox=(x, y, w, h),
                area=area,
                center=(cx, cy),
                contour=contour,
            )

        except Exception as e:
            logger.error(
                f"SegmentExtractionService: Ошибка извлечения сегмента {contour_idx}: {e}"
            )
            return None

    @staticmethod
    def extract_multiple_segments(
        image_bgr: np.ndarray,
        contours: List[np.ndarray],
        indices: Optional[List[int]] = None,
    ) -> List[ExtractedSegment]:
        """
        Извлекает несколько сегментов.

        Args:
            image_bgr: Исходное изображение
            contours: Список контуров
            indices: Индексы контуров для извлечения (None = все)

        Returns:
            Список ExtractedSegment
        """
        if indices is None:
            indices = list(range(len(contours)))

        results = []
        for idx in indices:
            if idx < len(contours):
                segment = SegmentExtractionService.extract_segment(
                    image_bgr, contours[idx], idx
                )
                if segment:
                    results.append(segment)

        return results


class SegmentPersistenceService:
    """
    Сервис для сохранения сегментов на диск.

    Управляет созданием директорий, сохранением PNG и обновлением JSON-списка.
    """

    def __init__(self, base_dir: str | Path | None = None):
        """
        Args:
            base_dir: Базовая директория для сохранения результатов
        """
        self.base_dir = Path(base_dir) if base_dir is not None else get_cv_results_dir()

    def _get_session_dir(self, session_id: str) -> Path:
        return self.base_dir / str(session_id or "cv_session")

    def _get_primary_output_kind(self, output_mode: str) -> str:
        normalized = str(output_mode or "").strip().lower()
        if normalized == "binary":
            return "mask"
        if normalized == "grayscale":
            return "grayscale"
        return "cutout"

    def _get_primary_output_path(self, saved, primary_output_kind: str) -> Optional[str]:
        if primary_output_kind == "mask":
            return str(saved.mask_path) if saved.mask_path is not None else None
        if primary_output_kind == "grayscale":
            return str(saved.grayscale_path) if saved.grayscale_path is not None else None
        return str(saved.cutout_path) if saved.cutout_path is not None else None

    def save_segment_png(
        self, segment: ExtractedSegment, session_id: str, output_mode: str = "cutout"
    ) -> Optional[str]:
        """
        Сохраняет сегмент как PNG файл.

        Args:
            segment: Извлечённый сегмент
            session_id: ID сессии для группировки файлов
            output_mode: Режим вывода ('cutout', 'binary', 'grayscale')

        Returns:
            Путь к сохранённому файлу или None
        """
        try:
            rgba = segment.rgba_image
            alpha = rgba[:, :, 3] if rgba.ndim == 3 and rgba.shape[2] >= 4 else None
            source_bgr = (
                cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
                if rgba.ndim == 3 and rgba.shape[2] >= 3
                else None
            )
            primary_output_kind = self._get_primary_output_kind(output_mode)
            saved = save_result(
                session_id,
                {
                    "x": int(segment.x),
                    "y": int(segment.y),
                    "w": int(segment.width),
                    "h": int(segment.height),
                    "source_image_id": "segment_extractor",
                },
                {
                    "type": "segment_export",
                    "mode_key": "Segmentation Segment",
                    "segment_output_mode": str(output_mode or "cutout"),
                    "segment_idx": int(segment.contour_idx),
                },
                alpha,
                [segment.contour] if segment.contour is not None else None,
                {
                    "segment_idx": int(segment.contour_idx),
                    "width": int(segment.width),
                    "height": int(segment.height),
                    "bbox": list(segment.bbox),
                    "area": float(segment.area),
                    "center": list(segment.center),
                    "output_mode": str(output_mode or "cutout"),
                },
                source_image=source_bgr,
                primary_output_kind=primary_output_kind,
                producer="segmentation",
                session_dir=self._get_session_dir(session_id),
            )

            primary_path = self._get_primary_output_path(saved, primary_output_kind)
            if not primary_path:
                primary_path = str(saved.meta_path)
            segment.saved_path = primary_path
            logger.info(f"SegmentPersistenceService: Сохранён {primary_path}")
            return primary_path

        except Exception as e:
            logger.error(f"SegmentPersistenceService: Ошибка сохранения: {e}")
            return None

    def get_segments_list(self, session_id: str) -> List[dict]:
        """
        Возвращает список сохранённых сегментов для сессии.

        Args:
            session_id: ID сессии

        Returns:
            Список словарей с метаданными сегментов
        """
        session_dir = self._get_session_dir(session_id)
        try:
            manifest_path = session_dir / "manifests" / "result_manifest.json"
            if manifest_path.exists():
                store = ArtifactStore(session_dir)
                manifest = ResultManifest.from_dict(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
                results: List[dict] = []
                for run in manifest.cv_runs:
                    if str(run.method_key or "").strip() != "Segmentation Segment":
                        continue
                    metrics = {}
                    if run.metrics_ref:
                        try:
                            loaded = store.load_json(run.metrics_ref)
                            if isinstance(loaded, dict):
                                metrics = loaded
                        except Exception:
                            metrics = {}
                    primary_kind = str(run.outputs.primary_output_kind or "").strip() or "cutout"
                    primary_ref = {
                        "mask": run.outputs.standard.mask_ref,
                        "grayscale": run.outputs.standard.grayscale_ref,
                        "cutout": run.outputs.standard.cutout_ref,
                    }.get(primary_kind, "")
                    if not primary_ref:
                        for item in run.outputs.extra:
                            if str(item.kind or "").strip() == primary_kind:
                                primary_ref = item.artifact_ref
                                break
                    primary_path = (
                        str(store.resolve_ref(primary_ref))
                        if primary_ref
                        else ""
                    )
                    results.append(
                        {
                            "filename": Path(primary_path).name if primary_path else "",
                            "path": primary_path,
                            "segment_idx": int(
                                metrics.get("segment_idx", -1)
                                if metrics.get("segment_idx", -1) is not None
                                else -1
                            ),
                            "timestamp": str(run.created_at or ""),
                            "size": [
                                int(metrics.get("width", 0) or 0),
                                int(metrics.get("height", 0) or 0),
                            ],
                            "bbox": list(metrics.get("bbox", []) or []),
                            "area": float(metrics.get("area", 0.0) or 0.0),
                            "center": list(metrics.get("center", []) or []),
                            "output_kind": primary_kind,
                            "cv_run_id": str(run.run_id or ""),
                        }
                    )
                return results
        except Exception as e:
            logger.warning(f"SegmentPersistenceService: Ошибка чтения списка: {e}")
        return []


class SegmentUIService:
    """
    Сервис для UI-операций с сегментами.

    Создаёт QImage для превью, генерирует overlay и т.д.
    """

    @staticmethod
    def create_preview_qimage(
        rgba: np.ndarray, output_mode: str = "cutout"
    ) -> Optional[QImage]:
        """
        Создаёт QImage для превью сегмента.

        Args:
            rgba: RGBA изображение (numpy array)
            output_mode: Режим вывода ('cutout', 'binary', 'grayscale')

        Returns:
            QImage или None при ошибке
        """
        try:
            h, w = rgba.shape[:2]

            if output_mode == "binary":
                # Бинарная маска
                alpha = rgba[:, :, 3]
                img = cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGRA)
                return QImage(
                    img.data, w, h, img.strides[0], QImage.Format.Format_RGBA8888
                ).copy()

            elif output_mode == "grayscale":
                # Оттенки серого с прозрачностью
                rgb = rgba[:, :, :3]
                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                alpha = rgba[:, :, 3]
                merged = cv2.merge([gray, gray, gray, alpha])
                return QImage(
                    merged.data, w, h, merged.strides[0], QImage.Format.Format_RGBA8888
                ).copy()

            else:
                # Cutout — полноцветное RGBA
                return QImage(
                    rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888
                ).copy()

        except Exception as e:
            logger.error(f"SegmentUIService: Ошибка создания превью: {e}")
            return None

    @staticmethod
    def create_overlay_image(
        width: int,
        height: int,
        contours: List[np.ndarray],
        selected_idx: Optional[int] = None,
        hover_idx: Optional[int] = None,
        alpha: int = 100,
        colors: Optional[List[Tuple[int, int, int]]] = None,
    ) -> QImage:
        """
        Создаёт overlay изображение с подсветкой контуров.

        Args:
            width, height: Размеры изображения
            contours: Список контуров
            selected_idx: Индекс выбранного контура (яркая подсветка)
            hover_idx: Индекс контура под курсором (средняя подсветка)
            alpha: Базовая прозрачность заливки (0-255)
            colors: Кастомные цвета для контуров

        Returns:
            QImage с overlay
        """
        overlay = np.zeros((height, width, 4), dtype=np.uint8)

        # Цвета по умолчанию
        if colors is None:
            colors = [
                (255, 0, 0),  # Красный
                (0, 255, 0),  # Зелёный
                (0, 0, 255),  # Синий
                (255, 255, 0),  # Жёлтый
                (255, 0, 255),  # Пурпурный
                (0, 255, 255),  # Голубой
                (255, 128, 0),  # Оранжевый
                (128, 0, 255),  # Фиолетовый
            ]

        for idx, contour in enumerate(contours):
            color = colors[idx % len(colors)]
            fill_alpha = alpha
            stroke_width = 1
            stroke_alpha = 255

            # Выбранный контур — самый яркий
            if selected_idx is not None and idx == selected_idx:
                fill_alpha = min(255, alpha + 100)
                stroke_width = 3
                # Жёлтая обводка для выбранного
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (255, 255, 0, 255), stroke_width
                )
            # Hover — средняя подсветка
            elif hover_idx is not None and idx == hover_idx:
                fill_alpha = min(255, alpha + 50)
                stroke_width = 2
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (*color, stroke_alpha), stroke_width
                )
            # Обычный контур
            else:
                cv2.drawContours(overlay, [contour], -1, (*color, fill_alpha), -1)
                cv2.drawContours(
                    overlay, [contour], -1, (*color, stroke_alpha), stroke_width
                )

        return QImage(
            overlay.data,
            width,
            height,
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()

    @staticmethod
    def create_single_contour_overlay(
        width: int,
        height: int,
        contour: np.ndarray,
        fill_color: Tuple[int, int, int] = (0, 255, 0),
        fill_alpha: int = 180,
        stroke_color: Tuple[int, int, int] = (255, 255, 0),
        stroke_width: int = 2,
    ) -> QImage:
        """
        Создаёт overlay с одним выбранным контуром.

        Args:
            width, height: Размеры изображения
            contour: Контур
            fill_color: BGR цвет заливки
            fill_alpha: Прозрачность заливки
            stroke_color: BGR цвет обводки
            stroke_width: Толщина обводки

        Returns:
            QImage с overlay
        """
        overlay = np.zeros((height, width, 4), dtype=np.uint8)

        # Заливка
        cv2.drawContours(overlay, [contour], -1, (*fill_color, fill_alpha), -1)
        # Обводка
        cv2.drawContours(overlay, [contour], -1, (*stroke_color, 255), stroke_width)

        return QImage(
            overlay.data,
            width,
            height,
            overlay.strides[0],
            QImage.Format.Format_RGBA8888,
        ).copy()


class SegmentNotificationService:
    """
    Сервис для уведомлений пользователя о сегментах.
    """

    @staticmethod
    def show_segment_saved_toast(parent_widget, filepath: str, duration_ms: int = 3000):
        """
        Показывает toast-уведомление о сохранении сегмента.

        Args:
            parent_widget: Родительский виджет для позиционирования
            filepath: Путь к сохранённому файлу
            duration_ms: Длительность показа (мс)
        """
        from PySide6.QtWidgets import QLabel
        from PySide6.QtCore import QTimer

        try:
            toast = QLabel(parent_widget)

            # Сокращаем путь для отображения
            short_path = Path(filepath).name
            toast.setText(
                parent_widget.tr("✅ Сегмент сохранён: {path}").format(path=short_path)
                if hasattr(parent_widget, "tr")
                else f"✅ Сегмент сохранён: {short_path}"
            )

            toast.setStyleSheet("""
                QLabel {
                    background-color: rgba(76, 175, 80, 230);
                    color: white;
                    padding: 10px 20px;
                    border-radius: 8px;
                    font-weight: bold;
                    font-size: 12px;
                }
            """)
            toast.adjustSize()

            # Позиционируем внизу родителя
            parent_rect = parent_widget.rect()
            toast.move(
                (parent_rect.width() - toast.width()) // 2,
                parent_rect.height() - toast.height() - 20,
            )
            toast.show()
            toast.raise_()

            # Автоматическое закрытие
            QTimer.singleShot(duration_ms, toast.deleteLater)

        except Exception as e:
            logger.warning(f"SegmentNotificationService: Ошибка показа toast: {e}")

    @staticmethod
    def show_extraction_error_toast(
        parent_widget, error_msg: str, duration_ms: int = 4000
    ):
        """Показывает toast с ошибкой."""
        from PySide6.QtWidgets import QLabel
        from PySide6.QtCore import QTimer

        try:
            toast = QLabel(parent_widget)
            toast.setText(f"❌ Ошибка: {error_msg}")

            toast.setStyleSheet("""
                QLabel {
                    background-color: rgba(244, 67, 54, 230);
                    color: white;
                    padding: 10px 20px;
                    border-radius: 8px;
                    font-weight: bold;
                    font-size: 12px;
                }
            """)
            toast.adjustSize()

            parent_rect = parent_widget.rect()
            toast.move(
                (parent_rect.width() - toast.width()) // 2,
                parent_rect.height() - toast.height() - 20,
            )
            toast.show()
            toast.raise_()

            QTimer.singleShot(duration_ms, toast.deleteLater)

        except Exception as e:
            logger.warning(f"SegmentNotificationService: Ошибка показа toast: {e}")
