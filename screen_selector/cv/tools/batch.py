"""
Batch processing with progress and cancellation.

Asynchronous batch processing of elements with a progress UI.
"""

import json
from dataclasses import dataclass, field
from typing import List, Optional, Any

from PySide6.QtCore import Signal, QRunnable, QThreadPool, QRect, Qt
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
from ..utils.source_image_guard import real_source_pixmap
from ..processing import run_mode_frame
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.cv.result_store.paths import get_recent_sessions_path
from screen_selector.cv.result_store.contracts import ConfigSnapshot
from ui_common.worker_result import WorkerSignals

logger = get_logger(__name__)


def _build_batch_algo_payload(panel, metrics_payload: dict | None = None) -> dict:
    from screen_selector.cv.settings_access import (
        cv_method_catalog_mode_for_panel,
    )

    mode_key = get_current_algo_mode_key(panel)
    cv_mode = cv_method_catalog_mode_for_panel(
        panel,
        context="CVBatch.algorithm_payload",
    )
    if cv_mode is None:
        raise RuntimeError("CV batch method catalog mode is unavailable.")
    payload = {
        "type": mode_key.lower(),
        "mode_key": mode_key,
        "cv_mode": cv_mode.value,
    }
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
        state = _resolve_output_selection_state(
            panel, mode_key, series_kind="cv_result"
        )
        return str(state.get("primary_output_kind") or "cutout")
    except Exception:
        return "cutout"


def _build_batch_structured_context(panel) -> dict:
    try:
        from screen_selector.cv.results.cv_saver import (
            _build_pipeline_structured_context,
        )

        return _build_pipeline_structured_context(panel)
    except Exception:
        return {}


def _build_batch_result_payloads(panel, frame) -> dict:
    try:
        from screen_selector.cv.results.cv_saver import _build_result_payloads

        return _build_result_payloads(panel, frame=frame)
    except Exception:
        return {}


@dataclass
class BatchElementResult:
    """Result of processing one element."""

    element_id: str
    success: bool
    error_message: str = ""
    contours_count: int = 0
    processing_time_ms: float = 0.0


@dataclass
class BatchResult:
    """Batch processing result."""

    total: int = 0
    success_count: int = 0
    error_count: int = 0
    results: List[BatchElementResult] = field(default_factory=list)
    total_time_ms: float = 0.0


class BatchSignals(WorkerSignals):
    """Signals for batch processing."""

    started = Signal()
    progress = Signal(int, int, str)  # current, total, element_name
    element_finished = Signal(object)  # BatchElementResult
    finished = Signal(object)  # BatchResult
    error = Signal(str)
    cancelled = Signal()


class BatchProcessingTask(QRunnable):
    """Batch processing task in a background thread."""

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
        try:
            self._process()
        finally:
            self.signals.release()

    def _process(self):
        import time
        from screen_selector.cv.result_store.store import save_result

        start_time = time.perf_counter()
        result = BatchResult(total=len(self.elements))
        self.signals.started.emit()
        base = real_source_pixmap(
            self.panel,
            operation="batch_processing_task",
            check_selected_area=False,
        )
        if base is None:
            message = "Batch processing requires a real source image."
            self.signals.error.emit(message)
            for elem in self.elements:
                item = BatchElementResult(
                    element_id=str(getattr(elem, "id", "")),
                    success=False,
                    error_message=message,
                )
                result.results.append(item)
                result.error_count += 1
            result.total_time_ms = (time.perf_counter() - start_time) * 1000
            self.signals.finished.emit(result)
            return

        for i, elem in enumerate(self.elements):
            if self._cancelled:
                self.signals.cancelled.emit()
                return

            elem_id = getattr(elem, "id", str(i))
            elem_name = getattr(elem, "name", f"Element {i+1}")
            self.signals.progress.emit(i, len(self.elements), elem_name)

            elem_start = time.perf_counter()

            try:
                if is_geometry_only_selection_area(elem):
                    raise ValueError(
                        "Geometry-only selection area cannot be processed as image ROI"
                    )
                rect = QRect(elem.x1, elem.y1, elem.width, elem.height)
                if rect.isEmpty():
                    raise ValueError("No rect")

                crop = base.copy(rect).toImage()
                roi_img = qimage_to_numpy_bgr(crop)
                frame = run_mode_frame(self.panel, roi_img)

                if frame.mask is None:
                    raise ValueError("No mask returned")

                # Save the result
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
                legacy_snapshot = ConfigSnapshot(
                    schema_version=1,
                    run_kind="batch_legacy",
                    method_key=str(algo.get("mode_key") or ""),
                    runtime=str(algo.get("runtime") or ""),
                    canonical_params=dict(algo),
                    ui_params=dict(algo),
                    reproducibility_status="lineage_unknown",
                    metadata={
                        "reproducibility_reason": (
                            "batch entrypoint has not yet adopted per-ROI immutable recipes"
                        )
                    },
                ).to_dict()
                save_result(
                    self.session_id,
                    roi_info,
                    algo,
                    frame.mask,
                    frame.contours,
                    dict(frame.metrics or {}),
                    source_image=roi_img,
                    config_snapshot=legacy_snapshot,
                    primary_output_kind=_build_batch_primary_output_kind(self.panel),
                    structured_context=_build_batch_structured_context(self.panel),
                    result_payloads=_build_batch_result_payloads(
                        self.panel,
                        frame,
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

        # Save to recent sessions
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
    """Batch processing progress dialog."""

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True
        self.setWindowTitle(self.tr("Пакетная обработка"))
        self.setMinimumWidth(500)
        self.setMinimumHeight(300)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Progress
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        # Status
        self.status_label = QLabel(self.tr("Подготовка..."))
        layout.addWidget(self.status_label)

        # Results table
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

        # Buttons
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

    def reject(self):
        if self._running:
            self._on_cancel()
            return
        super().reject()

    def closeEvent(self, event):
        if self._running:
            self._on_cancel()
            event.ignore()
            return
        super().closeEvent(event)

    def show_cancelled(self):
        self._running = False
        self.reject()

    def update_progress(self, current: int, total: int, name: str):
        percent = int((current / total) * 100) if total > 0 else 0
        self.progress_bar.setValue(percent)
        self.status_label.setText(
            self.tr("Обработка: {name} ({current}/{total})").format(
                name=name,
                current=current + 1,
                total=total,
            )
        )

    def add_result(self, result: BatchElementResult):
        row = self.results_table.rowCount()
        self.results_table.insertRow(row)
        self.results_table.setItem(row, 0, QTableWidgetItem(result.element_id))
        self.results_table.setItem(
            row, 1, QTableWidgetItem("OK" if result.success else self.tr("Нет"))
        )
        self.results_table.setItem(row, 2, QTableWidgetItem(str(result.contours_count)))
        self.results_table.setItem(
            row, 3, QTableWidgetItem(f"{result.processing_time_ms:.1f}")
        )

    def show_finished(self, result: BatchResult):
        self._running = False
        self.progress_bar.setValue(100)
        self.status_label.setText(
            self.tr(
                "Завершено: {success_count}/{total} успешно, время: {total_time_ms:.0f} мс"
            ).format(
                success_count=result.success_count,
                total=result.total,
                total_time_ms=result.total_time_ms,
            )
        )
        self.cancel_btn.setEnabled(False)
        self.close_btn.setEnabled(True)
        # The legacy batch worker still reads live panel parameters. Protect
        # that execution phase, then release the owner as soon as it completes.
        self.hide()
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.show()


def apply_batch_with_progress(panel) -> None:
    """
    Start batch processing with a progress dialog.

    Args:
        panel: CVPanel

    Returns:
        None; progress and completion are reported by signals.
    """
    existing = getattr(panel, "_batch_progress_dialog", None)
    if existing is not None:
        existing.show()
        existing.raise_()
        return
    gm = getattr(panel.mw, "selection_manager", None)
    base = real_source_pixmap(
        panel,
        operation="apply_batch_with_progress",
        check_selected_area=False,
        show_dialog=True,
    )
    if not gm or base is None:
        return None

    # Get the elements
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

    # Create the dialog
    dialog = BatchProgressDialog(panel)
    panel._batch_progress_dialog = dialog
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)

    def retire(*_args):
        if getattr(panel, "_batch_progress_dialog", None) is dialog:
            panel._batch_progress_dialog = None

    dialog.finished.connect(retire)
    dialog.destroyed.connect(retire)

    # Create the task
    task = BatchProcessingTask(panel, elems, session_id)

    # Connect signals
    task.signals.progress.connect(dialog.update_progress)
    task.signals.element_finished.connect(dialog.add_result)
    task.signals.finished.connect(dialog.show_finished)
    task.signals.cancelled.connect(dialog.show_cancelled)
    dialog.cancel_requested.connect(task.cancel)

    # Start
    QThreadPool.globalInstance().start(task)

    dialog.show()

    return None  # The result is passed through signals
