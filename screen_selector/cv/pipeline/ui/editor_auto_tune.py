from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QProgressDialog

from ..auto_tune import auto_tune_step

logger = logging.getLogger(__name__)


def open_steps_context_menu(editor, pos) -> None:
    item = editor.steps_list.itemAt(pos)
    if item is None:
        return

    row = editor.steps_list.row(item)
    if row >= 0:
        editor.steps_list.setCurrentRow(row)
    if row < 0 or row >= len(editor._spec.steps):
        return

    menu = QMenu(editor)
    act_auto_step = menu.addAction(editor.step_auto_btn.text())
    act_auto_to_here = menu.addAction(editor.tr("Авто до этого шага"))
    act_auto_to_here_soft = menu.addAction(
        editor.tr("Авто до этого шага (продолжать при ошибках)")
    )
    act_auto_all = menu.addAction(editor.tr("Авто все шаги"))
    act_auto_all_soft = menu.addAction(
        editor.tr("Авто все шаги (продолжать при ошибках)")
    )
    menu.addSeparator()
    act_llm = menu.addAction(editor.tr("Настройки LLM"))

    action = menu.exec(editor.steps_list.mapToGlobal(pos))
    if action == act_auto_step:
        editor._on_step_auto_tune_clicked()
        return
    if action == act_auto_to_here:
        auto_tune_steps(editor, 0, row, continue_on_error=False)
        return
    if action == act_auto_to_here_soft:
        auto_tune_steps(editor, 0, row, continue_on_error=True)
        return
    if action == act_auto_all:
        auto_tune_steps(editor, 0, len(editor._spec.steps) - 1, continue_on_error=False)
        return
    if action == act_auto_all_soft:
        auto_tune_steps(editor, 0, len(editor._spec.steps) - 1, continue_on_error=True)
        return
    if action == act_llm:
        editor._on_step_llm_settings_clicked()


def auto_tune_steps(editor, start_idx: int, end_idx: int, continue_on_error: bool) -> None:
    if not editor._spec.steps:
        return

    start = max(0, int(start_idx))
    end = min(len(editor._spec.steps) - 1, int(end_idx))
    if end < start:
        return

    steps = [
        editor._spec.steps[index]
        for index in range(start, end + 1)
        if editor._spec.steps[index].enabled
    ]
    if not steps:
        return

    progress = None
    if len(steps) > 1:
        progress = QProgressDialog(
            editor.tr("Автонастройка шагов..."),
            editor.tr("Отмена"),
            0,
            len(steps),
            editor,
        )
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

    changed_any = False
    tuned_count = 0
    skipped_unsupported = 0
    failed_count = 0
    failed_steps: list[str] = []

    for index, step in enumerate(steps, start=1):
        if progress is not None:
            try:
                if progress.wasCanceled():
                    break
                progress.setValue(index - 1)
                QApplication.processEvents()
            except Exception as exc:
                logger.debug(
                    "Pipeline editor auto-tune: failed to update progress dialog step=%s",
                    str(getattr(step, "id", "") or ""),
                    exc_info=exc,
                )

        ok, info = auto_tune_step(editor._panel, step)
        if not ok:
            if isinstance(info, dict) and info.get("error") == "unsupported_step":
                skipped_unsupported += 1
                continue
            failed_count += 1
            failed_steps.append(str(step.type))
            if not continue_on_error:
                if progress is not None:
                    try:
                        progress.cancel()
                    except Exception as exc:
                        logger.debug("Pipeline editor auto-tune: failed to cancel progress dialog", exc_info=exc)
                QMessageBox.warning(
                    editor,
                    editor.tr("Автонастройка прервана"),
                    editor.tr("Не удалось настроить один из шагов."),
                )
                return
            continue

        changed_any = True
        tuned_count += 1

    if progress is not None:
        try:
            progress.setValue(len(steps))
        except Exception as exc:
            logger.debug("Pipeline editor auto-tune: failed to finalize progress dialog", exc_info=exc)

    if not changed_any:
        return

    editor._set_preset_current()
    selected_step = editor._get_selected_step()
    selected_id = selected_step.id if selected_step is not None else None
    editor._reload_list(select_first=False)
    if selected_id:
        editor._select_step_id(selected_id)
    editor._notify_changed()

    try:
        editor._panel.apply()
    except Exception as exc:
        logger.debug("Pipeline editor auto-tune: failed to re-apply panel after tuning steps", exc_info=exc)

    if continue_on_error and failed_count:
        details = "\n".join(failed_steps[:10]) + (
            "\n..." if len(failed_steps) > 10 else ""
        )
        QMessageBox.information(
            editor,
            editor.tr("Автонастройка завершена с ошибками"),
            editor.tr("Настроено: %1; Не поддерживается: %2; Ошибок: %3")
            .replace("%1", str(int(tuned_count)))
            .replace("%2", str(int(skipped_unsupported)))
            .replace("%3", str(int(failed_count)))
            + (f"\n\n{details}" if details else ""),
        )
