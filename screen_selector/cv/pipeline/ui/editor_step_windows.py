from __future__ import annotations

import logging

from .step_settings_dialog import StepSettingsDialog

logger = logging.getLogger(__name__)


def close_missing_step_settings_windows(editor, keep_ids: set[str]) -> None:
    for step_id, window in list((editor._step_settings_windows or {}).items()):
        if step_id not in keep_ids:
            try:
                window.close()
            except Exception as exc:
                logger.debug(
                    "Pipeline step windows: failed to close missing step window step_id=%s",
                    step_id,
                    exc_info=exc,
                )
            try:
                editor._step_settings_windows.pop(step_id, None)
            except Exception as exc:
                logger.debug(
                    "Pipeline step windows: failed to drop missing step window from registry step_id=%s",
                    step_id,
                    exc_info=exc,
                )


def close_all_step_settings_windows(editor) -> None:
    for _, window in list((editor._step_settings_windows or {}).items()):
        try:
            window.close()
        except Exception as exc:
            logger.debug("Pipeline step windows: failed to close step settings window during bulk close", exc_info=exc)
    editor._step_settings_windows = {}


def close_step_settings_window(editor, step_id: str) -> None:
    step_id = str(step_id or "").strip()
    if not step_id:
        return
    window = editor._step_settings_windows.get(step_id)
    if window is None:
        return
    try:
        window.close()
    except Exception as exc:
        logger.debug(
            "Pipeline step windows: failed to close step settings window step_id=%s",
            step_id,
            exc_info=exc,
        )
    try:
        editor._step_settings_windows.pop(step_id, None)
    except Exception as exc:
        logger.debug(
            "Pipeline step windows: failed to remove step settings window from registry step_id=%s",
            step_id,
            exc_info=exc,
        )


def toggle_step_settings_window(editor, step_id: str) -> None:
    step_id = str(step_id or "").strip()
    if not step_id:
        return
    existing = editor._step_settings_windows.get(step_id)
    if existing is not None:
        try:
            existing.close()
        except Exception as exc:
            logger.debug(
                "Pipeline step windows: failed to close existing step settings window step_id=%s",
                step_id,
                exc_info=exc,
            )
        try:
            editor._step_settings_windows.pop(step_id, None)
        except Exception as exc:
            logger.debug(
                "Pipeline step windows: failed to remove existing step settings window step_id=%s",
                step_id,
                exc_info=exc,
            )
        return

    step = editor._get_step_by_id(step_id)
    if step is None:
        return

    dialog = StepSettingsDialog(editor, step, parent=editor)
    editor._step_settings_windows[step_id] = dialog
    try:
        dialog.finished.connect(
            lambda *_: editor._step_settings_windows.pop(step_id, None)
        )
    except Exception as exc:
        logger.debug(
            "Pipeline step windows: failed to connect dialog finished handler step_id=%s",
            step_id,
            exc_info=exc,
        )
    dialog.show()
    try:
        dialog.raise_()
        dialog.activateWindow()
    except Exception as exc:
        logger.debug(
            "Pipeline step windows: failed to raise/activate step settings dialog step_id=%s",
            step_id,
            exc_info=exc,
        )
