from __future__ import annotations

from ui_common import notifications

import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from ..persistence import (
    delete_user_pipeline_preset,
    export_pipeline_presets,
    get_builtin_pipeline_presets,
    import_pipeline_presets,
    load_user_pipeline_presets,
    save_last_preset_name,
    save_pipeline_spec,
    save_user_pipeline_preset,
)

logger = logging.getLogger(__name__)


def reload_presets(editor) -> None:
    editor.preset_box.blockSignals(True)
    try:
        editor.preset_box.clear()
        editor.preset_box.addItem(QCoreApplication.translate('PipelineEditorPresets', "Текущий"), None)

        current_mode = _editor_cv_mode(editor)
        builtin = get_builtin_pipeline_presets()
        for name in sorted(builtin.keys()):
            if _spec_cv_mode(builtin[name]) != current_mode:
                continue
            editor.preset_box.addItem(f"★ {name}", {"name": name, "builtin": True})

        try:
            user = load_user_pipeline_presets(editor._panel)
            editor._named_pipeline_library_error = ""
        except Exception as exc:
            logger.error(
                "Pipeline editor presets: named library unavailable",
                exc_info=exc,
            )
            editor._named_pipeline_library_error = str(exc)
            editor.preset_box.addItem(
                QCoreApplication.translate('PipelineEditorPresets', "⚠ Библиотека шаблонов недоступна"),
                {"library_error": True},
            )
            return
        for name in sorted(user.keys()):
            if _spec_cv_mode(user[name]) != current_mode:
                continue
            editor.preset_box.addItem(name, {"name": name, "builtin": False})
    finally:
        editor.preset_box.blockSignals(False)


def get_selected_preset_data(editor) -> Optional[Dict[str, Any]]:
    data = editor.preset_box.currentData()
    return data if isinstance(data, dict) else None


def apply_preset_data(editor, data: Dict[str, Any], silent: bool = False) -> None:
    if bool(data.get("library_error", False)):
        return
    preset_name = str(data.get("name") or "").strip()
    if not preset_name:
        return
    try:
        presets = (
            get_builtin_pipeline_presets()
            if bool(data.get("builtin", False))
            else load_user_pipeline_presets(editor._panel)
        )
    except Exception as exc:
        _show_library_error(editor, exc)
        return
    spec = presets.get(preset_name)
    if not spec:
        return
    if _spec_cv_mode(spec) != _editor_cv_mode(editor):
        notifications.warning(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Несовместимый режим"),
            QCoreApplication.translate('PipelineEditorPresets', "Шаблон создан для другого режима программы и не был применён."),
        )
        return
    importer = getattr(editor, "import_spec", None)
    if callable(importer):
        importer(
            spec,
            silent=silent,
            mutation_origin="preset",
            mutation_operation="apply_pipeline_preset",
        )
    else:
        editor.set_spec(spec, silent=silent)
    save_last_preset_name(editor._panel, preset_name)
    if silent:
        persist = getattr(editor, "_persist_pipeline_spec", None)
        if callable(persist):
            persist()
        else:
            save_pipeline_spec(editor._panel, editor.get_spec())


def set_preset_current(editor) -> None:
    editor.preset_box.blockSignals(True)
    try:
        editor.preset_box.setCurrentIndex(0)
    finally:
        editor.preset_box.blockSignals(False)
    try:
        save_last_preset_name(editor._panel, "")
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to clear last preset name", exc_info=exc)


def save_current_preset(editor) -> None:
    name, ok = QInputDialog.getText(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Сохранить шаблон схемы"),
        QCoreApplication.translate('PipelineEditorPresets', "Имя шаблона:"),
    )
    if not ok:
        return
    preset_name = str(name or "").strip()
    if not preset_name:
        return

    if preset_name in get_builtin_pipeline_presets():
        notifications.warning(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Нельзя сохранить"),
            QCoreApplication.translate('PipelineEditorPresets', "Имя совпадает со встроенным шаблоном."),
        )
        return

    try:
        existing = load_user_pipeline_presets(editor._panel)
    except Exception as exc:
        _show_library_error(editor, exc)
        return
    if preset_name in existing:
        result = QMessageBox.question(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Перезаписать шаблон?"),
            QCoreApplication.translate('PipelineEditorPresets', "Шаблон с таким именем уже существует. Перезаписать?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if result != QMessageBox.StandardButton.Yes:
            return

    try:
        save_user_pipeline_preset(
            editor._panel,
            preset_name,
            editor.get_spec(),
        )
    except Exception as exc:
        _show_library_error(editor, exc)
        return
    reload_presets(editor)
    for index in range(editor.preset_box.count()):
        data = editor.preset_box.itemData(index)
        if isinstance(data, dict) and data.get("name") == preset_name:
            editor.preset_box.setCurrentIndex(index)
            save_last_preset_name(editor._panel, preset_name)
            return


def delete_selected_preset(editor) -> None:
    data = get_selected_preset_data(editor)
    if not data:
        return
    if bool(data.get("builtin", False)):
        notifications.information(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Нельзя удалить"),
            QCoreApplication.translate('PipelineEditorPresets', "Встроенные шаблоны удалить нельзя."),
        )
        return
    preset_name = str(data.get("name") or "").strip()
    if not preset_name:
        return
    result = QMessageBox.question(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Удалить шаблон?"),
        QCoreApplication.translate('PipelineEditorPresets', "Удалить шаблон '{preset_name}'?").format(preset_name=preset_name),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
    )
    if result != QMessageBox.StandardButton.Yes:
        return
    try:
        deleted = delete_user_pipeline_preset(editor._panel, preset_name)
    except Exception as exc:
        _show_library_error(editor, exc)
        return
    if deleted:
        reload_presets(editor)
        editor.preset_box.setCurrentIndex(0)
        save_last_preset_name(editor._panel, "")


def export_presets(editor) -> None:
    path, _ = QFileDialog.getSaveFileName(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Экспорт шаблонов схем"),
        "",
        QCoreApplication.translate('PipelineEditorPresets', "JSON (*.json);;All Files (*)"),
    )
    if not path:
        return
    try:
        export_pipeline_presets(editor._panel, path, include_builtin=False)
    except Exception as exc:
        logger.debug("Pipeline editor presets: export failed path=%s", path, exc_info=exc)
        notifications.warning(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Ошибка"),
            QCoreApplication.translate('PipelineEditorPresets', "Не удалось экспортировать шаблоны."),
        )


def import_presets(editor) -> None:
    path, _ = QFileDialog.getOpenFileName(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Импорт шаблонов схем"),
        "",
        QCoreApplication.translate('PipelineEditorPresets', "JSON (*.json);;All Files (*)"),
    )
    if not path:
        return

    try:
        existing = load_user_pipeline_presets(editor._panel)
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to load existing user presets before import", exc_info=exc)
        existing = {}

    overwrite = False
    try:
        import json
        from pathlib import Path

        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if (
            isinstance(data, dict)
            and "presets" in data
            and isinstance(data["presets"], dict)
        ):
            data = data["presets"]
        if isinstance(data, dict):
            conflicts = [
                str(key).strip()
                for key in data.keys()
                if isinstance(key, str)
                and key.strip()
                and key.strip() in existing
                and key.strip() not in get_builtin_pipeline_presets()
            ]
            if conflicts:
                result = QMessageBox.question(
                    editor,
                    QCoreApplication.translate('PipelineEditorPresets', "Импорт: конфликт имён"),
                    QCoreApplication.translate('PipelineEditorPresets', "Некоторые шаблоны уже существуют. Перезаписать существующие?"),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No
                    | QMessageBox.StandardButton.Cancel,
                )
                if result == QMessageBox.StandardButton.Cancel:
                    return
                overwrite = result == QMessageBox.StandardButton.Yes
    except Exception as exc:
        logger.debug("Pipeline editor presets: failed to inspect imported preset file for conflicts", exc_info=exc)

    try:
        stats = import_pipeline_presets(editor._panel, path, overwrite=overwrite)
    except Exception as exc:
        logger.debug("Pipeline editor presets: import failed path=%s overwrite=%s", path, overwrite, exc_info=exc)
        notifications.warning(
            editor,
            QCoreApplication.translate('PipelineEditorPresets', "Ошибка"),
            QCoreApplication.translate('PipelineEditorPresets', "Не удалось импортировать шаблоны."),
        )
        return

    reload_presets(editor)
    notifications.information(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Импорт завершён"),
        QCoreApplication.translate('PipelineEditorPresets', "Импортировано: %1; Пропущено: %2; Перезаписано: %3")
        .replace("%1", str(int(stats.get("imported", 0))))
        .replace("%2", str(int(stats.get("skipped", 0))))
        .replace("%3", str(int(stats.get("overwritten", 0)))),
    )


def _spec_cv_mode(spec) -> str:
    mode = getattr(spec, "cv_mode", "general")
    return str(getattr(mode, "value", mode) or "general")


def _editor_cv_mode(editor) -> str:
    try:
        return _spec_cv_mode(editor.get_spec())
    except Exception:
        return "general"


def _show_library_error(editor, error: Exception) -> None:
    logger.error(
        "Pipeline editor presets: named library operation failed",
        exc_info=error,
    )
    notifications.warning(
        editor,
        QCoreApplication.translate('PipelineEditorPresets', "Библиотека шаблонов недоступна"),
        QCoreApplication.translate('PipelineEditorPresets',
            "Не удалось прочитать или изменить именованные шаблоны. "
            "Локальный черновик цепочки остаётся доступен. Повторите действие "
            "после проверки хранилища."
        ),
    )
