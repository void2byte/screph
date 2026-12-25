"""Asynchronous exact-source selector for Run and inspect."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from runtime.sources import (
    SourceResolver,
    SourceSpec,
    SourceTimingMode,
)
from ui_common.application_shutdown import application_shutdown_barrier

class _SourceResolutionOperation(QObject):
    """App-owned resolver lifetime, independent of the selector widget."""

    retired = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        thread: QThread,
        cancellation: threading.Event,
        barrier,
    ) -> None:
        super().__init__(barrier.parent())
        self.thread = thread
        self.cancellation = cancellation
        self._barrier = barrier
        self._complete = False
        self._launch_returned = False
        self._launch_exception = False
        self._finished_seen = False
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        thread.finished.connect(self._on_finished)
        barrier.retain(
            self, request_stop=self.request_stop,
            is_stopped=lambda: self._complete is True,
        )

    def start(self) -> None:
        _ACTIVE_SOURCE_RESOLUTIONS.add(self)
        self._timer.start()
        try:
            self.thread.start()
        except Exception:
            self._launch_exception = True
            self.cancellation.set()
            raise
        finally:
            self._launch_returned = True
            self._poll()

    @Slot()
    def _on_finished(self) -> None:
        self._finished_seen = True
        self._poll()

    @Slot()
    def request_stop(self) -> None:
        self.cancellation.set()
        if self.thread.isRunning():
            self.thread.requestInterruption()
        self._timer.start()

    @Slot()
    def _poll(self) -> None:
        if self._complete or not self._launch_returned:
            return
        if self.thread.isRunning():
            self._timer.stop()  # QThread.finished resumes retirement.
            return
        # QThread.finished can precede native thread-local destruction. wait(0)
        # proves the thread has ended without blocking a Qt event-loop turn.
        if (not self.thread.wait(0)
                or (self.thread.isFinished() and not self._finished_seen)):
            self._timer.start()
            return
        start_failed = (not self.thread.isFinished() and not self._launch_exception
                        and not self.cancellation.is_set())
        self._complete = True
        self._timer.stop()
        self._barrier.forget(self)
        _ACTIVE_SOURCE_RESOLUTIONS.discard(self)
        self.retired.emit(self.thread)
        if start_failed:
            self.failed.emit(self.tr("Не удалось запустить проверку источника."))
        self.thread.deleteLater()
        self.deleteLater()


_ACTIVE_SOURCE_RESOLUTIONS: set[_SourceResolutionOperation] = set()


class _SourceResolutionWorker(QThread):
    """One blocking resolver call; no worker-side Qt event loop is needed."""

    resolved = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(
        self,
        resolver: SourceResolver,
        path: str,
        timing: SourceTimingMode,
        cancellation: threading.Event,
    ) -> None:
        super().__init__()
        self._resolver = resolver
        self._path = path
        self._timing = timing
        self._cancellation = cancellation

    def run(self) -> None:
        try:
            source = self._resolver.resolve_file(
                self._path,
                timing=self._timing,
                is_cancelled=self._cancellation.is_set,
                progress=self.progress.emit,
            )
            if not isinstance(source, SourceSpec):
                raise TypeError("source resolver returned an invalid spec")
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.resolved.emit(source)


class SourceSelector(QWidget):
    """Resolve files off-thread and snapshot current Capture explicitly."""

    source_resolved = Signal(object)
    resolution_failed = Signal(str)

    def __init__(
        self,
        resolver: SourceResolver | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._static_ui_translations = []
        if resolver is not None and not isinstance(resolver, SourceResolver):
            raise TypeError("resolver must implement SourceResolver")
        self._resolver = resolver
        self._source: SourceSpec | None = None
        self._thread: QThread | None = None
        self._cancellation: threading.Event | None = None
        self._editable = True
        self._shutting_down = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self.source_label = QLabel(self)
        self.source_label.setWordWrap(True)
        root.addWidget(self.source_label)

        row = QHBoxLayout()
        self.file_button = QPushButton(QCoreApplication.translate('SourceSelector', 'Файл…'), self)
        self._static_ui_translations.append(lambda target=self.file_button: target.setText(QCoreApplication.translate('SourceSelector', 'Файл…')))
        self.current_button = QPushButton(QCoreApplication.translate('SourceSelector', 'Текущий Capture'), self)
        self._static_ui_translations.append(lambda target=self.current_button: target.setText(QCoreApplication.translate('SourceSelector', 'Текущий Capture')))
        self.cancel_button = QPushButton(QCoreApplication.translate('SourceSelector', 'Отмена'), self)
        self._static_ui_translations.append(lambda target=self.cancel_button: target.setText(QCoreApplication.translate('SourceSelector', 'Отмена')))
        self.cancel_button.setVisible(False)
        row.addWidget(self.file_button)
        row.addWidget(self.current_button)
        row.addWidget(self.cancel_button)
        root.addLayout(row)

        timing_row = QHBoxLayout()
        timing_label = QLabel(QCoreApplication.translate('SourceSelector', 'Видео:'), self)
        timing_row.addWidget(timing_label)
        self._static_ui_translations.append(lambda target=timing_label: target.setText(QCoreApplication.translate('SourceSelector', 'Видео:')))
        self.timing_combo = QComboBox(self)
        self.timing_combo.addItem(QCoreApplication.translate('SourceSelector', 'реальное время'), SourceTimingMode.NATIVE)
        self._static_ui_translations.append(lambda target=self.timing_combo, index=self.timing_combo.count() - 1: target.setItemText(index, QCoreApplication.translate('SourceSelector', 'реальное время')))
        self.timing_combo.addItem(QCoreApplication.translate('SourceSelector', 'максимальная скорость'), SourceTimingMode.FASTEST)
        self._static_ui_translations.append(lambda target=self.timing_combo, index=self.timing_combo.count() - 1: target.setItemText(index, QCoreApplication.translate('SourceSelector', 'максимальная скорость')))
        timing_row.addWidget(self.timing_combo, 1)
        root.addLayout(timing_row)

        self.progress_label = QLabel(self)
        self.progress_label.setWordWrap(True)
        root.addWidget(self.progress_label)

        self.file_button.clicked.connect(self._choose_file)
        self.current_button.clicked.connect(self._snapshot_current)
        self.cancel_button.clicked.connect(self.cancel_resolution)
        self._render_source()

    def set_context_source(
        self,
        source: SourceSpec | None,
        *,
        editable: bool,
    ) -> None:
        if source is not None and not isinstance(source, SourceSpec):
            raise TypeError("source must be a SourceSpec or None")
        self._source = source
        self._editable = bool(editable)
        self._render_source()
        self._update_controls()

    def resolve_path(
        self,
        path: str,
        *,
        timing: SourceTimingMode | None = None,
    ) -> None:
        if self._resolver is None:
            raise RuntimeError("Source resolver is unavailable")
        if self._shutting_down:
            raise RuntimeError("Source selector is shutting down")
        if not self._editable:
            raise RuntimeError("close the active execution session before changing source")
        if self._thread is not None:
            raise RuntimeError("Source resolution is already active")
        selected_timing = timing or self.timing_combo.currentData()
        try:
            selected_timing = SourceTimingMode(selected_timing)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid source timing") from exc
        barrier = application_shutdown_barrier()
        if barrier.quitting:
            raise RuntimeError("application shutdown is in progress")
        cancellation = threading.Event()
        thread = _SourceResolutionWorker(
            self._resolver,
            str(path),
            selected_timing,
            cancellation,
        )
        thread.resolved.connect(self._on_resolved)
        thread.failed.connect(self._on_failed)
        thread.progress.connect(self._on_progress)
        operation = _SourceResolutionOperation(thread, cancellation, barrier)
        operation.retired.connect(self._release_thread)
        operation.failed.connect(self._on_failed)
        self.destroyed.connect(operation.request_stop)
        self._thread = thread
        self._cancellation = cancellation
        self.progress_label.setText(QCoreApplication.translate('SourceSelector', 'Проверка digest и media metadata…'))
        self._update_controls()
        operation.start()

    def shutdown(self) -> None:
        self._shutting_down = True
        thread = self._thread
        cancellation = self._cancellation
        if cancellation is not None:
            cancellation.set()
        if thread is not None and thread.isRunning():
            thread.requestInterruption()
        self._thread = None
        self._cancellation = None
        self._update_controls()

    def _choose_file(self) -> None:
        if self._resolver is None:
            return
        extensions = tuple(self._resolver.supported_file_extensions())
        pattern = " ".join(f"*{suffix}" for suffix in extensions)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate('SourceSelector', 'Выберите image или video source'),
            self._initial_directory(),
            self.tr("Источники ({pattern})").format(pattern=pattern),
        )
        if selected:
            try:
                self.resolve_path(selected)
            except Exception as exc:
                self._on_failed(f"{type(exc).__name__}: {exc}")

    def _snapshot_current(self) -> None:
        if self._resolver is None or not self._editable:
            return
        try:
            source = self._resolver.snapshot_current()
            if not isinstance(source, SourceSpec):
                raise TypeError("source resolver returned an invalid spec")
        except Exception as exc:
            self._on_failed(f"{type(exc).__name__}: {exc}")
            return
        self.progress_label.setText(QCoreApplication.translate('SourceSelector', 'Текущий Capture source зафиксирован.'))
        self.source_resolved.emit(source)

    def cancel_resolution(self) -> None:
        """Cancel the current lookup while keeping the selector reusable."""
        if self._cancellation is not None:
            self._cancellation.set()
            self.progress_label.setText(QCoreApplication.translate('SourceSelector', 'Отмена проверки source…'))

    @Slot(object)
    def _on_resolved(self, source: object) -> None:
        if (self._shutting_down or self._cancellation is None
                or self._cancellation.is_set()):
            return
        if not isinstance(source, SourceSpec):
            self._on_failed("TypeError: source resolver returned an invalid spec")
            return
        self.progress_label.setText(QCoreApplication.translate('SourceSelector', 'Source проверен и зафиксирован.'))
        self.source_resolved.emit(source)

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        if self._shutting_down:
            return
        normalized = str(message or "Source resolution failed")
        self.progress_label.setText(normalized)
        self.resolution_failed.emit(normalized)

    @Slot(int, int)
    def _on_progress(self, processed: int, total: int) -> None:
        if (self._shutting_down or self._cancellation is None
                or self._cancellation.is_set()):
            return
        if total > 0:
            percent = min(100, max(0, int(processed * 100 / total)))
            self.progress_label.setText(
                QCoreApplication.translate('SourceSelector', 'Проверка content digest: {percent}% ({processed} / {total} bytes)').format(percent=percent, processed=processed, total=total)
            )
        else:
            self.progress_label.setText(
                QCoreApplication.translate('SourceSelector', 'Проверка content digest: {processed} bytes').format(processed=processed)
            )

    @Slot(object)
    def _release_thread(self, thread: QThread) -> None:
        if self._thread is thread:
            self._thread = None
            self._cancellation = None
            self._update_controls()

    def _render_source(self) -> None:
        source = self._source
        if source is None:
            self.source_label.setText(QCoreApplication.translate('SourceSelector', 'Source не выбран.'))
            self.source_label.setToolTip("")
            return
        space = source.coordinate_space
        self.source_label.setText(
            f"{source.kind.value} · {space.width}×{space.height}\n"
            f"{source.source_id}"
        )
        self.source_label.setToolTip(
            self.tr("Ссылка: {ref}\nРевизия: {revision}\nРевизия координат: {coordinates}").format(
                ref=source.source_ref, revision=source.source_revision, coordinates=space.revision,
            )
        )

    def _update_controls(self) -> None:
        resolver_available = self._resolver is not None
        busy = self._thread is not None
        enabled = (
            resolver_available
            and self._editable
            and not busy
            and not self._shutting_down
        )
        self.file_button.setEnabled(enabled)
        self.current_button.setEnabled(enabled)
        self.timing_combo.setEnabled(enabled)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy)
        if not resolver_available:
            reason = QCoreApplication.translate('SourceSelector', 'Capture source resolver отсутствует в composition.')
            self.file_button.setToolTip(reason)
            self.current_button.setToolTip(reason)
        elif not self._editable:
            reason = QCoreApplication.translate('SourceSelector', 'Закройте active session, чтобы изменить source.')
            self.file_button.setToolTip(reason)
            self.current_button.setToolTip(reason)
        else:
            self.file_button.setToolTip(QCoreApplication.translate('SourceSelector', 'Проверить image/video и создать exact source'))
            self.current_button.setToolTip(
                self.tr("Использовать выбранное окно, монитор, область или проверенный медиаисточник Capture")
            )

    def _initial_directory(self) -> str:
        if self._source is None:
            return ""
        path = Path(self._source.source_ref)
        return str(path.parent) if path.is_absolute() else ""

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            for translate_static in self._static_ui_translations:
                translate_static()
            self._render_source()
            self._update_controls()


__all__ = ["SourceSelector"]
