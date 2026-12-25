from __future__ import annotations

from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication, QMenu, QProgressDialog

from ...context_feedback.menu import add_step_message
from ..auto_tune import auto_tune_step
from ..models import pipeline_spec_semantic_digest
from ..mutation_service import clone_pipeline_spec

logger = logging.getLogger(__name__)


def _chosen(menu, editor, pos):
    try:
        return menu.exec(editor.steps_list.mapToGlobal(pos))
    finally:
        menu.deleteLater()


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
    remove = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Удалить шаг"))
    remove.setShortcut("Delete")
    add_step_message(menu, editor._panel, editor.step_previews, "step_id", [editor._spec.steps[row].id])
    menu.addSeparator()
    scope = getattr(editor, "authoring_scope", None)
    if scope is not None and scope.active and getattr(scope, "lab", None) is not None:
        save_fragment = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Сохранить фрагмент в опыте"))
        ablate = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Создать вариант без этапа"))
        chosen = _chosen(menu, editor, pos)
        if chosen == remove:
            editor._on_remove_step_clicked()
        elif chosen == save_fragment:
            scope.lab._action(scope.lab.save_fragment)
        elif chosen == ablate:
            scope.lab._action(scope.lab.ablate_selected)
        return
    if scope is not None and scope.active:
        chosen = _chosen(menu, editor, pos)
        if chosen == remove:
            editor._on_remove_step_clicked()
        return
    act_auto_step = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Подобрать параметры шага"))
    act_auto_to_here = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Авто до этого шага"))
    act_auto_to_here_soft = menu.addAction(
        QCoreApplication.translate('PipelineEditorAutoTune', "Авто до этого шага (продолжать при ошибках)")
    )
    act_auto_all = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Авто все шаги"))
    act_auto_all_soft = menu.addAction(
        QCoreApplication.translate('PipelineEditorAutoTune', "Авто все шаги (продолжать при ошибках)")
    )
    menu.addSeparator()
    act_llm = menu.addAction(QCoreApplication.translate('PipelineEditorAutoTune', "Подключения к моделям"))

    action = _chosen(menu, editor, pos)
    if action == remove:
        editor._on_remove_step_clicked()
        return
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

    base_spec = editor.get_spec()
    base_generation = editor.get_pipeline_authority_generation()
    candidate = clone_pipeline_spec(base_spec)
    start = max(0, int(start_idx))
    end = min(len(candidate.steps) - 1, int(end_idx))
    if end < start:
        return

    steps = [
        candidate.steps[index]
        for index in range(start, end + 1)
        if candidate.steps[index].enabled
    ]
    if not steps:
        return

    progress = None
    if len(steps) > 1:
        progress = QProgressDialog(
            QCoreApplication.translate('PipelineEditorAutoTune', "Автонастройка шагов..."),
            QCoreApplication.translate('PipelineEditorAutoTune', "Отмена"),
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

        ok, info = auto_tune_step(
            editor._panel,
            step,
            cv_mode=candidate.cv_mode,
        )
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
                notifications.warning(
                    editor,
                    QCoreApplication.translate('PipelineEditorAutoTune', "Автонастройка прервана"),
                    QCoreApplication.translate('PipelineEditorAutoTune', "Не удалось настроить один из шагов."),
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

    selected_step = editor._get_selected_step()
    selected_id = selected_step.id if selected_step is not None else None
    try:
        editor.apply_spec_transition(
            candidate,
            expected_spec_id=base_spec.spec_id,
            expected_revision=base_spec.revision,
            expected_semantic_digest=pipeline_spec_semantic_digest(
                base_spec
            ),
            silent=False,
            mutation_operation="auto_tune_pipeline_steps",
            mutation_identity_policy="preserve",
            expected_authority_generation=base_generation,
        )
    except Exception:
        logger.exception(
            "Pipeline editor auto-tune: stale or rejected tuned candidate"
        )
        notifications.warning(
            editor,
            QCoreApplication.translate('PipelineEditorAutoTune', "Автонастройка не применена"),
            QCoreApplication.translate('PipelineEditorAutoTune',
                "Цепочка изменилась во время автонастройки. "
                "Запустите автонастройку ещё раз."
            ),
        )
        return

    editor._set_preset_current()
    if selected_id:
        editor._select_step_id(selected_id)

    try:
        editor._panel.apply()
    except Exception as exc:
        logger.debug("Pipeline editor auto-tune: failed to re-apply panel after tuning steps", exc_info=exc)

    if continue_on_error and failed_count:
        details = "\n".join(failed_steps[:10]) + (
            "\n..." if len(failed_steps) > 10 else ""
        )
        notifications.information(
            editor,
            QCoreApplication.translate('PipelineEditorAutoTune', "Автонастройка завершена с ошибками"),
            QCoreApplication.translate('PipelineEditorAutoTune', "Настроено: %1; Не поддерживается: %2; Ошибок: %3")
            .replace("%1", str(int(tuned_count)))
            .replace("%2", str(int(skipped_unsupported)))
            .replace("%3", str(int(failed_count)))
            + (f"\n\n{details}" if details else ""),
        )
