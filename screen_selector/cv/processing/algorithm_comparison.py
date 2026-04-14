"""
Сравнение нескольких CV-алгоритмов.

Позволяет запустить несколько алгоритмов параллельно
и сравнить их результаты визуально.
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import time
import numpy as np

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QCheckBox,
    QPushButton,
    QGroupBox,
)
from PySide6.QtGui import QPixmap

from .algorithms_runner import run_mode_frame
from ..panel.constants import get_current_algo_mode_key, set_current_algo_mode
from ..utils import get_logger

logger = get_logger(__name__)


@dataclass
class ComparisonResult:
    """Результат обработки одним алгоритмом."""

    mode: str
    success: bool = False
    error_message: str = ""
    mask: Optional[np.ndarray] = None
    contours: Optional[List[np.ndarray]] = None
    contours_count: int = 0
    mask_pixels: int = 0
    processing_time_ms: float = 0.0
    preview: Optional[QPixmap] = None
    score: float = 0.0  # Автоматическая оценка качества


def _calculate_score(mask: np.ndarray, contours: List, time_ms: float) -> float:
    """Рассчитать оценку качества результата."""
    if mask is None:
        return 0.0

    score = 0.0

    # Покрытие маски (0-40 баллов)
    total_pixels = mask.size
    mask_pixels = np.count_nonzero(mask)
    coverage = mask_pixels / total_pixels if total_pixels > 0 else 0
    # Оптимальное покрытие 10-50%
    if 0.1 <= coverage <= 0.5:
        score += 40 * (1 - abs(coverage - 0.3) / 0.3)
    else:
        score += 20 * min(coverage * 2, 1)

    # Количество контуров (0-30 баллов)
    num_contours = len(contours) if contours else 0
    if 1 <= num_contours <= 20:
        score += 30
    elif num_contours > 20:
        score += max(0, 30 - (num_contours - 20))

    # Скорость (0-30 баллов)
    if time_ms < 100:
        score += 30
    elif time_ms < 500:
        score += 20
    elif time_ms < 1000:
        score += 10

    return min(100, score)


class AlgorithmComparisonRunner:
    """Запуск нескольких алгоритмов для сравнения."""

    def __init__(self, panel, image: np.ndarray):
        self.panel = panel
        self.image = image

    def run_single(self, mode: str) -> ComparisonResult:
        """Запустить один алгоритм."""
        result = ComparisonResult(mode=mode)

        try:
            # Временно изменить режим в panel
            original_mode = get_current_algo_mode_key(self.panel)
            set_current_algo_mode(self.panel, mode)

            start = time.perf_counter()
            try:
                frame = run_mode_frame(self.panel, self.image)
            finally:
                # Восстановить режим даже если алгоритм завершился ошибкой
                set_current_algo_mode(self.panel, original_mode)

            result.processing_time_ms = (time.perf_counter() - start) * 1000

            if frame.mask is not None:
                result.success = True
                result.mask = frame.mask
                result.contours = frame.contours
                result.contours_count = len(frame.contours) if frame.contours else 0
                result.mask_pixels = np.count_nonzero(frame.mask)
                result.score = _calculate_score(
                    frame.mask, frame.contours, result.processing_time_ms
                )

                if frame.preview_qimg is not None:
                    result.preview = QPixmap.fromImage(frame.preview_qimg).scaled(
                        150, 150, Qt.AspectRatioMode.KeepAspectRatio
                    )
            else:
                result.error_message = "No mask returned"

        except Exception as e:
            result.error_message = str(e)
            logger.error(f"Comparison run failed for {mode}: {e}")

        return result

    def run_comparison(
        self, modes: List[str], parallel: bool = True
    ) -> List[ComparisonResult]:
        """Запустить сравнение нескольких алгоритмов."""
        results = []

        if parallel and len(modes) > 1:
            # Параллельный запуск (ограничено из-за Qt)
            # В реальности Qt виджеты требуют потокобезопасности
            for mode in modes:
                results.append(self.run_single(mode))
        else:
            for mode in modes:
                results.append(self.run_single(mode))

        # Сортировать по score
        results.sort(key=lambda r: r.score, reverse=True)

        return results


class ComparisonDialog(QDialog):
    """Диалог сравнения алгоритмов."""

    result_selected = Signal(object)  # ComparisonResult

    # Алгоритмы для сравнения
    AVAILABLE_MODES = [
        "Color",
        "Edges",
        "Color-KMeans",
        "Seg-GrabCut",
        "Seg-Superpixels",
        "Connected-Components",
        "Contours",
    ]

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self.panel = panel
        self.results: List[ComparisonResult] = []
        self.setWindowTitle(self.tr("Сравнение алгоритмов"))
        self.setMinimumSize(600, 400)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Выбор алгоритмов
        select_group = QGroupBox(self.tr("Алгоритмы для сравнения"))
        select_layout = QHBoxLayout(select_group)

        self.checkboxes: Dict[str, QCheckBox] = {}
        for mode in self.AVAILABLE_MODES:
            cb = QCheckBox(mode)
            cb.setChecked(mode in ["Color", "Edges", "KMeans"])
            self.checkboxes[mode] = cb
            select_layout.addWidget(cb)

        layout.addWidget(select_group)

        # Кнопка запуска
        self.run_btn = QPushButton(self.tr("Сравнить"))
        self.run_btn.clicked.connect(self._run_comparison)
        layout.addWidget(self.run_btn)

        # Сетка результатов
        self.results_group = QGroupBox(self.tr("Результаты"))
        self.results_layout = QGridLayout(self.results_group)
        layout.addWidget(self.results_group)

        # Кнопки
        btn_layout = QHBoxLayout()
        self.apply_btn = QPushButton(self.tr("Применить лучший"))
        self.apply_btn.clicked.connect(self._apply_best)
        self.apply_btn.setEnabled(False)
        self.close_btn = QPushButton(self.tr("Закрыть"))
        self.close_btn.clicked.connect(self.reject)
        btn_layout.addStretch()
        btn_layout.addWidget(self.apply_btn)
        btn_layout.addWidget(self.close_btn)
        layout.addLayout(btn_layout)

    def _run_comparison(self):
        """Запустить сравнение выбранных алгоритмов."""
        # Получить выбранные режимы
        selected = [mode for mode, cb in self.checkboxes.items() if cb.isChecked()]
        if not selected:
            return

        # Получить изображение
        if self.panel.last_roi is None:
            return

        self.run_btn.setEnabled(False)
        self.run_btn.setText(self.tr("Обработка..."))

        # Запустить сравнение
        runner = AlgorithmComparisonRunner(self.panel, self.panel.last_roi)
        self.results = runner.run_comparison(selected)

        # Очистить предыдущие результаты
        for i in reversed(range(self.results_layout.count())):
            self.results_layout.itemAt(i).widget().deleteLater()

        # Показать результаты
        for i, result in enumerate(self.results):
            col = i % 3
            row = i // 3

            widget = self._create_result_widget(result, i == 0)
            self.results_layout.addWidget(widget, row, col)

        self.run_btn.setEnabled(True)
        self.run_btn.setText(self.tr("Сравнить"))
        self.apply_btn.setEnabled(len(self.results) > 0)

    def _create_result_widget(
        self, result: ComparisonResult, is_best: bool
    ) -> QGroupBox:
        """Создать виджет для одного результата."""
        title = f"{'⭐ ' if is_best else ''}{result.mode}"
        group = QGroupBox(title)
        layout = QVBoxLayout(group)

        # Превью
        if result.preview:
            preview_label = QLabel()
            preview_label.setPixmap(result.preview)
            preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(preview_label)

        # Метрики
        if result.success:
            metrics_text = (
                f"Score: {result.score:.0f}%\n"
                f"Контуров: {result.contours_count}\n"
                f"Время: {result.processing_time_ms:.0f} мс"
            )
        else:
            metrics_text = f"Ошибка: {result.error_message[:30]}"

        metrics_label = QLabel(metrics_text)
        layout.addWidget(metrics_label)

        # Кнопка применить
        apply_btn = QPushButton(self.tr("Применить"))
        apply_btn.clicked.connect(lambda: self._apply_result(result))
        layout.addWidget(apply_btn)

        if is_best:
            group.setStyleSheet("QGroupBox { border: 2px solid green; }")

        return group

    def _apply_result(self, result: ComparisonResult):
        """Применить выбранный результат."""
        self.result_selected.emit(result)

        # Установить режим в panel
        set_current_algo_mode(self.panel, result.mode)

        # Применить маску
        if result.mask is not None:
            self.panel.last_mask = result.mask
            self.panel.last_contours = result.contours
            from ..panel.overlay import update_overlay_for_roi

            update_overlay_for_roi(self.panel)

        self.accept()

    def _apply_best(self):
        """Применить лучший результат."""
        if self.results:
            self._apply_result(self.results[0])


def open_comparison_dialog(panel) -> None:
    """Открыть диалог сравнения алгоритмов."""
    dialog = ComparisonDialog(panel, panel)
    dialog.exec()

