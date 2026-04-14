"""
Batch-обработка с прогрессом и отменой.

Асинхронная пакетная обработка элементов с UI прогресса.
"""

import json
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional, Any
from datetime import datetime

from PySide6.QtCore import QObject, Signal, QRunnable, QThreadPool
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QProgressBar,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QHBoxLayout,
)

from ..panel.constants import get_current_algo_mode_key
from ..utils import qimage_to_numpy_bgr, get_logger, metrics
from ..processing import run_mode_frame
from vision.cv_store.paths import get_recent_sessions_path

logger = get_logger(__name__)


def _build_batch_algo_payload(panel, metrics_payload: dict | None = None) -> dict:
    mode_key = get_current_algo_mode_key(panel)
    payload = {"type": mode_key.lower(), "mode_key": mode_key}
    try:
        from screen_selector.cv.results.cv_saver import (
            _build_pipeline_applied_config,
            _get_algo_params,
        )

        if mode_key == "Pipeline":
            payload.update(
                _build_pipeline_applied_config(panel, dict(metrics_payload or {}))
            )
        else:
            payload.update(_get_algo_params(panel, mode_key))
    except Exception:
        pass
    return payload


def _build_batch_primary_output_kind(panel) -> str:
    try:
        from screen_selector.cv.results.cv_saver import (
            _resolve_output_selection_state,
        )

        mode_key = get_current_algo_mode_key(panel)
        state = _resolve_output_selection_state(panel, mode_key, series_kind="cv_result")
        return str(state.get("primary_output_kind") or "cutout")
    except Exception:
        return "cutout"


@dataclass
class BatchElementResult:
    """Результат обработки одного элемента."""

    element_id: str
    success: bool
    error_message: str = ""
    contours_count: int = 0
    processing_time_ms: float = 0.0


@dataclass
class BatchResult:
    """Результат batch-обработки."""

    total: int = 0
    success_count: int = 0
    error_count: int = 0
    results: List[BatchElementResult] = field(default_factory=list)
    total_time_ms: float = 0.0


class BatchSignals(QObject):
    """Сигналы для batch-обработки."""

    started = Signal()
    progress = Signal(int, int, str)  # current, total, element_name
    element_finished = Signal(object)  # BatchElementResult
    finished = Signal(object)  # BatchResult
    error = Signal(str)
    cancelled = Signal()


class BatchProcessingTask(QRunnable):
    """Задача batch-обработки в фоновом потоке."""

    def __init__(self, panel, elements: List[Any], session_id: str):
        super().__init__()
        self.panel = panel
        self.elements = elements
        self.session_id = session_id
        self.signals = BatchSignals()
        self._cancelled = False
        self.setAutoDelete(True)

    def cancel(self):
        self._cancelled = True

    def run(self):
        import time
        from vision.cv_store.store import save_result

        start_time = time.perf_counter()
        base = self.panel.mw.canvas_view.base_pixmap

        result = BatchResult(total=len(self.elements))
        self.signals.started.emit()

        for i, elem in enumerate(self.elements):
            if self._cancelled:
                self.signals.cancelled.emit()
                return

            elem_id = getattr(elem, "id", str(i))
            elem_name = getattr(elem, "name", f"Element {i+1}")
            self.signals.progress.emit(i, len(self.elements), elem_name)

            elem_start = time.perf_counter()

            try:
                rect = getattr(elem, "rect", None)
                if not rect:
                    raise ValueError("No rect")

                crop = base.copy(rect).toImage()
                roi_img = qimage_to_numpy_bgr(crop)
                frame = run_mode_frame(self.panel, roi_img)

                if frame.mask is None:
                    raise ValueError("No mask returned")

                # Сохранить результат
                roi_info = {
                    "x": int(rect.x()),
                    "y": int(rect.y()),
                    "w": int(rect.width()),
                    "h": int(rect.height()),
                    "source_image_id": "canvas",
                }
                algo = _build_batch_algo_payload(
                    self.panel,
                    dict(frame.metrics or {}),
                )
                save_result(
                    self.session_id,
                    roi_info,
                    algo,
                    frame.mask,
                    frame.contours,
                    dict(frame.metrics or {}),
                    source_image=roi_img,
                    primary_output_kind=_build_batch_primary_output_kind(
                        self.panel
                    ),
                )

                elem_result = BatchElementResult(
                    element_id=elem_id,
                    success=True,
                    contours_count=len(frame.contours) if frame.contours else 0,
                    processing_time_ms=(time.perf_counter() - elem_start) * 1000,
                )
                result.success_count += 1

            except Exception as e:
                elem_result = BatchElementResult(
                    element_id=elem_id,
                    success=False,
                    error_message=str(e),
                    processing_time_ms=(time.perf_counter() - elem_start) * 1000,
                )
                result.error_count += 1
                logger.error(f"Batch element {elem_id} failed: {e}")

            result.results.append(elem_result)
            self.signals.element_finished.emit(elem_result)

        result.total_time_ms = (time.perf_counter() - start_time) * 1000
        metrics.record("batch_processing", result.total_time_ms)

        # Сохранить в recent sessions
        try:
            recent_path = get_recent_sessions_path()
            recent_path.parent.mkdir(parents=True, exist_ok=True)
            recent = []
            if recent_path.exists():
                recent = json.loads(recent_path.read_text(encoding="utf-8"))
            if self.session_id and self.session_id not in recent:
                recent.insert(0, self.session_id)
                recent = recent[:10]
            recent_path.write_text(
                json.dumps(recent, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

        self.signals.finished.emit(result)
        logger.info(f"Batch completed: {result.success_count}/{result.total} success")


class BatchProgressDialog(QDialog):
    """Диалог прогресса batch-обработки."""

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Пакетная обработка"))
        self.setMinimumWidth(500)
        self.setMinimumHeight(300)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Прогресс
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        # Статус
        self.status_label = QLabel(self.tr("Подготовка..."))
        layout.addWidget(self.status_label)

        # Таблица результатов
        self.results_table = QTableWidget()
        self.results_table.setColumnCount(4)
        self.results_table.setHorizontalHeaderLabels(
            [
                self.tr("Элемент"),
                self.tr("Статус"),
                self.tr("Контуров"),
                self.tr("Время (мс)"),
            ]
        )
        layout.addWidget(self.results_table)

        # Кнопки
        btn_layout = QHBoxLayout()
        self.cancel_btn = QPushButton(self.tr("Отмена"))
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.close_btn = QPushButton(self.tr("Закрыть"))
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setEnabled(False)
        btn_layout.addStretch()
        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(self.close_btn)
        layout.addLayout(btn_layout)

    def _on_cancel(self):
        self.cancel_requested.emit()
        self.status_label.setText(self.tr("Отмена..."))
        self.cancel_btn.setEnabled(False)

    def update_progress(self, current: int, total: int, name: str):
        percent = int((current / total) * 100) if total > 0 else 0
        self.progress_bar.setValue(percent)
        self.status_label.setText(self.tr(f"Обработка: {name} ({current+1}/{total})"))

    def add_result(self, result: BatchElementResult):
        row = self.results_table.rowCount()
        self.results_table.insertRow(row)
        self.results_table.setItem(row, 0, QTableWidgetItem(result.element_id))
        self.results_table.setItem(
            row, 1, QTableWidgetItem("✓" if result.success else "✗")
        )
        self.results_table.setItem(row, 2, QTableWidgetItem(str(result.contours_count)))
        self.results_table.setItem(
            row, 3, QTableWidgetItem(f"{result.processing_time_ms:.1f}")
        )

    def show_finished(self, result: BatchResult):
        self.progress_bar.setValue(100)
        self.status_label.setText(
            self.tr(
                f"Завершено: {result.success_count}/{result.total} успешно, "
                f"время: {result.total_time_ms:.0f} мс"
            )
        )
        self.cancel_btn.setEnabled(False)
        self.close_btn.setEnabled(True)


def apply_batch_with_progress(panel) -> Optional[BatchResult]:
    """
    Запустить batch-обработку с диалогом прогресса.

    Args:
        panel: CVPanel

    Returns:
        BatchResult или None если отменено
    """
    gm = getattr(panel.mw, "selection_manager", None)
    base = panel.mw.canvas_view.base_pixmap
    if not gm or not base or base.isNull():
        return None

    # Получить элементы
    try:
        if hasattr(gm, "get_all_elements_flat"):
            elems = gm.get_all_elements_flat()
        elif hasattr(gm, "elements"):
            elems = list(gm.elements.values())
        else:
            elems = []
    except Exception:
        elems = []

    if not elems:
        return None

    session_id = (
        panel.session_id_edit.text().strip()
        if hasattr(panel, "session_id_edit")
        else "cv_session"
    )

    # Создать диалог
    dialog = BatchProgressDialog(panel)

    # Создать задачу
    task = BatchProcessingTask(panel, elems, session_id)

    # Подключить сигналы
    task.signals.progress.connect(dialog.update_progress)
    task.signals.element_finished.connect(dialog.add_result)
    task.signals.finished.connect(dialog.show_finished)
    task.signals.cancelled.connect(dialog.reject)
    dialog.cancel_requested.connect(task.cancel)

    # Запустить
    QThreadPool.globalInstance().start(task)

    # Показать диалог (блокирующий)
    dialog.exec()

    return None  # Результат передаётся через сигналы
