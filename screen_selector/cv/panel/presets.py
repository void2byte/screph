import logging

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QInputDialog

from ui_common import notifications


logger = logging.getLogger(__name__)


def _run_reported(panel, title: str, operation, *arguments):
    """Run a preset file operation; the user sees why it failed."""
    try:
        operation(panel, *arguments)
    except Exception as exc:
        logger.warning("CVPanel presets: %s failed", operation.__name__, exc_info=exc)
        notifications.warning(
            panel, title,
            QCoreApplication.translate("CVPanelPresets", "Операция не выполнена: {error}").format(error=exc),
        )


def apply_preset(panel, name: str):
    from screen_selector.cv.presets.manager import (
        apply_preset as pm_apply_preset,
    )

    pm_apply_preset(panel, name)


def save_current_preset(panel):
    from screen_selector.cv.presets.manager import (
        save_current_preset as pm_save_current_preset,
    )

    title = QCoreApplication.translate("CVPanelPresets", "Сохранить набор параметров")
    name, ok = QInputDialog.getText(
        panel,
        title,
        QCoreApplication.translate("CVPanelPresets", "Имя набора параметров:"),
    )
    if not ok or not name:
        return
    _run_reported(panel, title, pm_save_current_preset, name)


def import_preset(panel):
    from screen_selector.cv.presets.manager import (
        import_presets as pm_import_presets,
    )

    title = QCoreApplication.translate("CVPanelPresets", "Импорт набора параметров")
    path, _ = QFileDialog.getOpenFileName(
        panel,
        title,
        "",
        QCoreApplication.translate("CVPanelPresets", "JSON (*.json)"),
    )
    if not path:
        return
    _run_reported(panel, title, pm_import_presets, path)


def export_presets(panel):
    from screen_selector.cv.presets.manager import (
        export_presets as pm_export_presets,
    )

    title = QCoreApplication.translate("CVPanelPresets", "Экспорт наборов параметров")
    path, _ = QFileDialog.getSaveFileName(
        panel,
        title,
        "presets.json",
        QCoreApplication.translate("CVPanelPresets", "JSON (*.json)"),
    )
    if not path:
        return
    _run_reported(panel, title, pm_export_presets, path)


def load_recent_session(panel, sid: str):
    if sid:
        panel.session_id_edit.setText(sid)


def connect_preset_signals(panel):
    from screen_selector.cv.panel.tooltips import on_segment_geometry_changed

    panel.preset_box.currentTextChanged.connect(lambda name: apply_preset(panel, name))
    panel.save_preset_btn.clicked.connect(lambda: save_current_preset(panel))
    panel.export_presets_btn.clicked.connect(lambda: export_presets(panel))
    panel.import_preset_btn.clicked.connect(lambda: import_preset(panel))
    panel.recent_sessions_box.currentTextChanged.connect(
        lambda sid: load_recent_session(panel, sid)
    )
    panel.mode_box.currentIndexChanged.connect(panel._on_mode_changed)
    if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
        panel.single_method_box.currentIndexChanged.connect(panel._on_mode_changed)
    try:
        panel.segment_geometry_box.currentIndexChanged.connect(
            lambda idx: on_segment_geometry_changed(panel, idx)
        )
    except Exception as exc:
        logger.debug(
            "CVPanel presets: failed to connect segment_geometry_box persistence signal: %s",
            exc,
        )
