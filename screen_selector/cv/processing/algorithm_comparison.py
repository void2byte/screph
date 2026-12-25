"""
Comparison of several CV algorithms.

Lets you run several algorithms in parallel
and compare their results visually.
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import time
import numpy as np

from PySide6.QtCore import QCoreApplication, Qt, Signal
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

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from ..utils.selection_context_guard import require_current_selection_context

from .algorithms_runner import run_mode_frame
from ..panel.constants import get_current_algo_mode_key, set_current_algo_mode
from ..utils import get_logger

logger = get_logger(__name__)


@dataclass
class ComparisonResult:
    """Result of processing with one algorithm."""

    mode: str
    success: bool = False
    error_message: str = ""
    mask: Optional[np.ndarray] = None
    contours: Optional[List[np.ndarray]] = None
    contours_count: int = 0
    mask_pixels: int = 0
    processing_time_ms: float = 0.0
    preview: Optional[QPixmap] = None
    score: float = 0.0  # Automatic quality assessment


def _calculate_score(mask: np.ndarray, contours: List, time_ms: float) -> float:
    """Calculate the quality score of a result."""
    if mask is None:
        return 0.0

    score = 0.0

    # Mask coverage (0-40 points)
    total_pixels = mask.size
    mask_pixels = np.count_nonzero(mask)
    coverage = mask_pixels / total_pixels if total_pixels > 0 else 0
    # Optimal coverage 10-50%
    if 0.1 <= coverage <= 0.5:
        score += 40 * (1 - abs(coverage - 0.3) / 0.3)
    else:
        score += 20 * min(coverage * 2, 1)

    # Number of contours (0-30 points)
    num_contours = len(contours) if contours else 0
    if 1 <= num_contours <= 20:
        score += 30
    elif num_contours > 20:
        score += max(0, 30 - (num_contours - 20))

    # Speed (0-30 points)
    if time_ms < 100:
        score += 30
    elif time_ms < 500:
        score += 20
    elif time_ms < 1000:
        score += 10

    return min(100, score)


class AlgorithmComparisonRunner:
    """Run several algorithms for comparison."""

    def __init__(self, panel, image: np.ndarray):
        self.panel = panel
        self.image = image

    def run_single(self, mode: str) -> ComparisonResult:
        """Run one algorithm."""
        result = ComparisonResult(mode=mode)

        try:
            # Temporarily change the mode in the panel
            original_mode = get_current_algo_mode_key(self.panel)
            set_current_algo_mode(self.panel, mode)

            start = time.perf_counter()
            try:
                frame = run_mode_frame(self.panel, self.image)
            finally:
                # Restore the mode even if the algorithm ended with an error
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
        """Run a comparison of several algorithms."""
        results = []

        if parallel and len(modes) > 1:
            # Parallel run (limited because of Qt)
            # In practice Qt widgets require thread safety
            for mode in modes:
                results.append(self.run_single(mode))
        else:
            for mode in modes:
                results.append(self.run_single(mode))

        # Sort by score
        results.sort(key=lambda r: r.score, reverse=True)

        return results


class ComparisonDialog(QDialog):
    """Algorithm comparison dialog."""

    result_selected = Signal(object)  # ComparisonResult

    # Algorithms to compare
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
        self._result_context = None
        self._result_roi = None
        self.setWindowTitle(self.tr("Сравнение алгоритмов"))
        self.setMinimumSize(600, 400)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Algorithm selection
        select_group = QGroupBox(self.tr("Алгоритмы для сравнения"))
        select_layout = QHBoxLayout(select_group)

        self.checkboxes: Dict[str, QCheckBox] = {}
        for mode in self.AVAILABLE_MODES:
            cb = QCheckBox(mode)
            cb.setChecked(mode in ["Color", "Edges", "KMeans"])
            self.checkboxes[mode] = cb
            select_layout.addWidget(cb)

        layout.addWidget(select_group)

        # Run button
        self.run_btn = QPushButton(self.tr("Сравнить"))
        self.run_btn.clicked.connect(self._run_comparison)
        layout.addWidget(self.run_btn)

        # Results grid
        self.results_group = QGroupBox(self.tr("Результаты"))
        self.results_layout = QGridLayout(self.results_group)
        layout.addWidget(self.results_group)

        # Buttons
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
        """Run a comparison of the selected algorithms."""
        # Get the selected modes
        selected = [mode for mode, cb in self.checkboxes.items() if cb.isChecked()]
        if not selected:
            return

        # Get the image
        if self.panel.last_roi is None:
            return

        if not require_current_selection_context(
            self.panel, operation="compare_algorithms", show_dialog=True
        ):
            return
        self._result_context = self.panel.current_selection_context_token()
        self._result_roi = self.panel.last_roi.copy()

        self.run_btn.setEnabled(False)
        self.run_btn.setText(self.tr("Обработка..."))

        # Start the comparison
        runner = AlgorithmComparisonRunner(self.panel, self.panel.last_roi)
        self.results = runner.run_comparison(selected)

        # Clear previous results
        for i in reversed(range(self.results_layout.count())):
            self.results_layout.itemAt(i).widget().deleteLater()

        # Show the results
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
        """Create a widget for one result."""
        title = f"{'⭐ ' if is_best else ''}{result.mode}"
        group = QGroupBox(title)
        layout = QVBoxLayout(group)

        # Preview
        if result.preview:
            preview_label = QLabel()
            preview_label.setPixmap(result.preview)
            preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(preview_label)

        # Metrics
        if result.success:
            metrics_text = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Score: {score:.0f}%\n"
                    "Контуров: {contours_count}\n"
                    "Время: {processing_time_ms:.0f} мс",
                ).format(
                    score=result.score,
                    contours_count=result.contours_count,
                    processing_time_ms=result.processing_time_ms,
                )
            )
        else:
            metrics_text = QCoreApplication.translate(
                "CVMessages",
                "Ошибка: {value}",
            ).format(value=result.error_message[:30])

        metrics_label = QLabel(metrics_text)
        layout.addWidget(metrics_label)

        # Apply button
        apply_btn = QPushButton(self.tr("Применить"))
        apply_btn.clicked.connect(lambda: self._apply_result(result))
        layout.addWidget(apply_btn)

        if is_best:
            group.setStyleSheet("QGroupBox { border: 2px solid green; }")

        return group

    def _apply_result(self, result: ComparisonResult):
        """Apply the selected result."""
        if (
            self._result_context != self.panel.current_selection_context_token()
            or not np.array_equal(self._result_roi, self.panel.last_roi)
            or not require_current_selection_context(
                self.panel, operation="apply_algorithm_comparison", show_dialog=False
            )
        ):
            notifications.warning(
                self,
                QCoreApplication.translate(
                    "CVSelectionContextGuard", "Результат CV устарел"
                ),
                QCoreApplication.translate(
                    "CVSelectionContextGuard",
                    "Рамка или источник изображения изменились. Повторно запустите CV перед использованием результата.",
                ),
            )
            return
        self.result_selected.emit(result)

        # Set the mode in the panel
        set_current_algo_mode(self.panel, result.mode)

        # Apply the mask
        if result.mask is not None:
            self.panel.last_mask = result.mask
            self.panel.last_contours = result.contours
            from ..panel.overlay import update_overlay_for_roi

            update_overlay_for_roi(self.panel)

        self.accept()

    def _apply_best(self):
        """Apply the best result."""
        if self.results:
            self._apply_result(self.results[0])


def open_comparison_dialog(panel) -> None:
    """Open the algorithm comparison dialog."""
    dialog = ComparisonDialog(panel, panel)
    show_non_blocking_dialog(dialog)
