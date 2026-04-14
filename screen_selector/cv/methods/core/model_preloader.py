"""
SAM model preloader with progress dialog.

When the user selects a SAM method from the mode_box, this module
starts loading the model in a background thread and shows a
QProgressDialog with cancel support.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import QProgressDialog, QApplication

logger = logging.getLogger(__name__)

# SAM mode names that require preloading
_SAM_BACKEND_MAP = {
    "SAM-Mobile": "mobile_sam",
    "SAM-Fast": "fast_sam",
    "SAM-Efficient": "efficient_sam",
}


class _ModelLoadThread(QThread):
    """Background thread for model loading."""

    finished = Signal(str)      # backend_name on success
    failed = Signal(str, str)   # backend_name, error_message

    def __init__(self, backend_name: str, parent=None):
        super().__init__(parent)
        self.backend_name = backend_name
        self._cancelled = False

    def run(self):
        try:
            from vision.sam.sam_inference import get_backend

            backend = get_backend(self.backend_name)
            if self._cancelled:
                return
            backend._ensure_loaded()
            if not self._cancelled:
                self.finished.emit(self.backend_name)
        except Exception as e:
            if not self._cancelled:
                self.failed.emit(self.backend_name, str(e))

    def cancel(self):
        self._cancelled = True


# Currently running loader (singleton to avoid multiple loaders)
_current_loader: Optional[_ModelLoadThread] = None
_current_dialog: Optional[QProgressDialog] = None


def is_sam_mode(mode_key: str) -> bool:
    """Check if the mode_key corresponds to a SAM method."""
    return mode_key in _SAM_BACKEND_MAP


def _is_already_loaded(backend_name: str) -> bool:
    """Check if backend model is already cached and loaded."""
    from vision.sam.sam_inference import _BACKEND_CACHE

    backend = _BACKEND_CACHE.get(backend_name)
    return backend is not None and backend._loaded


def preload_model(panel, mode_key: str) -> None:
    """Start preloading SAM model with progress dialog.

    Called from ``on_mode_changed`` when user selects a SAM method.
    """
    global _current_loader, _current_dialog

    backend_name = _SAM_BACKEND_MAP.get(mode_key)
    if not backend_name:
        return

    # Already loaded — skip
    if _is_already_loaded(backend_name):
        logger.debug("SAM model %s already loaded, skipping preload", backend_name)
        return

    # Cancel any previous loading
    _cancel_current()

    # Create progress dialog
    dialog = QProgressDialog(
        panel.tr(f"Загрузка модели {mode_key}...\nЭто может занять некоторое время при первом запуске."),
        panel.tr("Отмена"),
        0,
        0,  # indeterminate
        panel,
    )
    dialog.setWindowTitle(panel.tr("Загрузка модели"))
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(0)  # Show immediately
    dialog.setAutoClose(True)
    dialog.setAutoReset(True)
    dialog.setMinimumWidth(350)

    # Create loader thread
    loader = _ModelLoadThread(backend_name, panel)

    def _on_finished(name: str):
        global _current_loader, _current_dialog
        logger.info("SAM model %s preloaded successfully", name)
        if _current_dialog and not _current_dialog.wasCanceled():
            _current_dialog.close()
        _current_loader = None
        _current_dialog = None

    def _on_failed(name: str, error: str):
        global _current_loader, _current_dialog
        logger.error("SAM model %s preload failed: %s", name, error)
        if _current_dialog:
            _current_dialog.close()
        _current_loader = None
        _current_dialog = None
        try:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                panel,
                panel.tr("Ошибка загрузки модели"),
                panel.tr(f"Не удалось загрузить модель {mode_key}:\n{error}"),
            )
        except Exception:
            pass

    def _on_canceled():
        global _current_loader, _current_dialog
        logger.info("SAM model preload canceled by user")
        if _current_loader:
            _current_loader.cancel()
        _current_loader = None
        _current_dialog = None

    loader.finished.connect(_on_finished)
    loader.failed.connect(_on_failed)
    dialog.canceled.connect(_on_canceled)

    _current_loader = loader
    _current_dialog = dialog

    loader.start()
    dialog.show()


def _cancel_current():
    """Cancel current loading if any."""
    global _current_loader, _current_dialog

    if _current_loader is not None:
        _current_loader.cancel()
        _current_loader.wait(2000)
        _current_loader = None

    if _current_dialog is not None:
        try:
            _current_dialog.close()
        except Exception:
            pass
        _current_dialog = None
